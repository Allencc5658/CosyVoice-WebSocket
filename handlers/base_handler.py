import asyncio
import json
import time
from abc import ABC, abstractmethod
from typing import Dict, Any
import numpy as np

import websockets
import torch
import numpy as np

from core.models import SynthesisResult
from core.direct_telephony_converter import DirectTelephonyConverter
from utils.logger import get_logger

logger = get_logger(__name__)


class BaseHandler(ABC):
    """合成处理器基类"""
    
    def __init__(self, cosyvoice_model, synthesis_timeout: float = 60.0, telephony_config: Dict[str, Any] = None):
        self.cosyvoice = cosyvoice_model
        self.synthesis_timeout = synthesis_timeout
        
        # 获取模型的实际采样率
        self.model_sample_rate = getattr(cosyvoice_model, 'sample_rate', 24000)
        
        # 初始化电话音频转换器
        self.telephony_config = telephony_config or {'enabled': False}
        self.audio_converter = None
        
        if self.telephony_config.get('enabled', False):
            try:
                self.audio_converter = DirectTelephonyConverter(self.telephony_config, self.model_sample_rate)
                logger.info(f"📞 处理器启用电话模式: {self.model_sample_rate}Hz → {self.telephony_config.get('sample_rate', 8000)}Hz ({self.telephony_config.get('codec', 'ulaw').upper()})")
            except Exception as e:
                logger.error(f"❌ 电话音频转换器初始化失败: {e}")
                self.telephony_config['enabled'] = False
    
    @abstractmethod
    async def process_request(self, websocket: websockets.WebSocketServerProtocol, 
                            request_data: Dict[str, Any], session_id: str, 
                            connection_id: str) -> None:
        """处理合成请求"""
        pass
    
    async def send_error(self, websocket: websockets.WebSocketServerProtocol, 
                        message: str, error_code: str = "GENERAL_ERROR"):
        """发送错误消息"""
        error_response = {
            "type": "error",
            "error_code": error_code,
            "message": message,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(error_response))
        except Exception as e:
            logger.error(f"发送错误消息失败: {e}")
    
    async def send_status(self, websocket: websockets.WebSocketServerProtocol, 
                         status: str, message: str):
        """发送状态消息"""
        status_response = {
            "type": "status",
            "status": status,
            "message": message,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(status_response))
        except Exception as e:
            logger.error(f"发送状态消息失败: {e}")
    
    async def send_audio_chunk(self, websocket: websockets.WebSocketServerProtocol, 
                              audio_data: bytes, chunk_id: int, 
                              audio_duration: float = 0.0, sample_rate: int = None):
        """发送音频数据块"""
        import base64
        
        # 使用模型的实际采样率
        if sample_rate is None:
            sample_rate = self.model_sample_rate
        
        # 根据电话模式决定是否进行格式转换
        if self.telephony_config.get('enabled', False) and self.audio_converter:
            try:
                # 转换为电话格式
                converted_data = self.audio_converter.convert_to_telephony(audio_data, chunk_id)
                final_sample_rate = self.audio_converter.get_output_sample_rate()
                final_audio_data = converted_data
                codec_info = self.audio_converter.get_output_codec()
                
                # 重新计算音频时长
                if codec_info == 'ulaw':
                    # μ-law格式每个样本1字节
                    num_samples = len(final_audio_data)
                else:
                    # PCM格式每个样本2字节
                    num_samples = len(final_audio_data) // 2
                audio_duration = num_samples / final_sample_rate
                
                logger.debug(f"📞 Chunk {chunk_id} 已转换: {len(audio_data)}→{len(final_audio_data)} bytes, {codec_info}@{final_sample_rate}Hz")
                
            except Exception as e:
                logger.error(f"❌ Chunk {chunk_id} 转换失败: {e}，使用原始格式")
                # 转换失败时使用原始格式
                final_sample_rate = sample_rate
                final_audio_data = audio_data
                codec_info = 'pcm'
                if audio_duration == 0.0:
                    num_samples = len(audio_data) // 2
                    audio_duration = num_samples / sample_rate
        else:
            # 标准模式：保持原始格式
            final_sample_rate = sample_rate
            final_audio_data = audio_data
            codec_info = 'pcm'
            if audio_duration == 0.0:
                num_samples = len(audio_data) // 2
                audio_duration = num_samples / sample_rate
        
        response = {
            "type": "audio_chunk",
            "chunk_id": chunk_id,
            "audio_data": base64.b64encode(final_audio_data).decode('utf-8'),
            "audio_duration": audio_duration,
            "sample_rate": final_sample_rate,
            "codec": codec_info,
            "audio_size_bytes": len(final_audio_data),
            "is_final": False,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(response))
        except Exception as e:
            logger.error(f"发送音频块失败: {e}")
    
    async def send_synthesis_complete(self, websocket: websockets.WebSocketServerProtocol, 
                                    session_id: str, result: SynthesisResult):
        """发送合成完成消息"""
        response = {
            "type": "synthesis_complete",
            "session_id": session_id,
            "total_chunks": result.total_chunks,
            "total_duration": result.total_duration,
            "total_audio_duration": result.total_audio_duration,
            "rtf": result.rtf,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(response))
        except Exception as e:
            logger.error(f"发送合成完成消息失败: {e}")
    
    async def run_synthesis_with_timeout(self, synthesis_generator, websocket: websockets.WebSocketServerProtocol,
                                       session_id: str, connection_id: str, 
                                       active_connections: Dict[str, Any]) -> SynthesisResult:
        """
        运行带超时控制的合成任务
        
        Args:
            synthesis_generator: 模型合成迭代器
            websocket: WebSocket连接
            session_id: 会话ID
            connection_id: 连接ID
            active_connections: 活跃连接字典
            
        Returns:
            SynthesisResult: 合成结果
        """
        total_audio_duration = 0.0
        sample_rate = self.model_sample_rate
        chunk_id = 0
        
        try:
            for model_output in synthesis_generator:
                # 检查连接是否仍然活跃
                if connection_id not in active_connections:
                    logger.warning(f"连接已断开，停止合成: {connection_id[:8]}")
                    break
                
                # 转换音频数据
                audio_data = (model_output['tts_speech'].numpy() * (2 ** 15)).astype(np.int16).tobytes()
                
                # 计算这个chunk的音频时长
                num_samples = len(audio_data) // 2
                chunk_audio_duration = num_samples / sample_rate
                total_audio_duration += chunk_audio_duration
                
                # 发送音频块
                await self.send_audio_chunk(websocket, audio_data, chunk_id, chunk_audio_duration, sample_rate)
                chunk_id += 1
                
                # 避免阻塞事件循环
                await asyncio.sleep(0.001)
            
            return SynthesisResult(
                success=True,
                total_chunks=chunk_id,
                total_duration=0.0,  # 将在调用者中设置
                total_audio_duration=total_audio_duration,
                rtf=0.0  # 将在调用者中计算
            )
            
        except Exception as e:
            logger.error(f"合成任务执行错误: {e}")
            raise
    
    def set_random_seed(self, seed: int):
        """设置随机种子"""
        if seed is not None:
            torch.manual_seed(seed)
            if torch.cuda.is_available():
                torch.cuda.manual_seed(seed)
    
    def cleanup_gpu_memory(self):
        """清理GPU内存"""
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        import gc
        gc.collect()
    
    def cleanup_telephony_converter(self):
        """清理电话音频转换器"""
        if self.audio_converter:
            try:
                self.audio_converter.cleanup()
                logger.info("📞 电话音频转换器已清理")
            except Exception as e:
                logger.error(f"❌ 清理电话音频转换器失败: {e}")
    
    def get_telephony_stats(self) -> Dict[str, Any]:
        """获取电话转换器统计信息"""
        if self.audio_converter:
            return self.audio_converter.get_stats()
        return {'enabled': False}
