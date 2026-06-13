import asyncio
import time
from typing import Dict, Any
import numpy as np

import websockets

from handlers.base_handler import BaseHandler
from core.models import SFTRequest, SynthesisResult
from utils.logger import get_logger

logger = get_logger(__name__)


class SFTHandler(BaseHandler):
    """SFT语音合成处理器"""
    
    def __init__(self, cosyvoice_model, synthesis_timeout: float = 60.0, telephony_config: Dict[str, Any] = None):
        super().__init__(cosyvoice_model, synthesis_timeout, telephony_config)
    
    def clean_audio_tail(self, audio_data: bytes, num_samples: int) -> bytes:
        """清理音频尾部的杂音
        
        Args:
            audio_data: 原始音频字节数据
            num_samples: 音频采样点数
            
        Returns:
            清理后的音频字节数据
        """
        # 转换为numpy数组进行分析
        audio_array = np.frombuffer(audio_data, dtype=np.int16)
        
        # 分析音频尾部能量
        tail_length = min(4410, len(audio_array) // 4)  # 检查最后0.2秒或1/4长度
        if tail_length < 100:  # 太短则不处理
            return audio_data
            
        tail_samples = audio_array[-tail_length:]
        tail_energy = np.mean(np.abs(tail_samples))
        overall_energy = np.mean(np.abs(audio_array))
        
        # 如果尾部能量显著低于整体，可能是杂音或静音
        if tail_energy < overall_energy * 0.1:  # 尾部能量小于10%
            # 寻找能量突然下降的位置
            # 使用动态窗口大小：10ms窗口，根据实际采样率计算
            window_size = int(self.model_sample_rate * 0.01)  # 10ms窗口
            energies = []
            
            for i in range(0, len(audio_array) - window_size, window_size):
                window = audio_array[i:i + window_size]
                energy = np.mean(np.abs(window))
                energies.append(energy)
            
            if len(energies) > 2:
                # 找到能量显著下降的位置
                threshold = overall_energy * 0.2
                for i in range(len(energies) - 1, -1, -1):
                    if energies[i] > threshold:
                        # 在这个位置截断音频
                        cut_point = (i + 1) * window_size
                        if cut_point < len(audio_array) * 0.8:  # 确保不会切掉太多
                            logger.info(f"🔇 检测到尾部杂音，在位置 {cut_point}/{len(audio_array)} 截断")
                            audio_array = audio_array[:cut_point]
                            break
        
        return audio_array.tobytes()
    
    async def process_request(self, websocket: websockets.WebSocketServerProtocol, 
                            request_data: Dict[str, Any], session_id: str, 
                            connection_id: str, active_connections: Dict[str, Any],
                            update_activity_func) -> None:
        """处理SFT合成请求"""
        start_time = time.time()
        
        try:
            # 解析请求参数
            sft_request = SFTRequest(**request_data)
            logger.info(f"🎯 SFT合成 [{connection_id[:8]}]: {sft_request.tts_text[:50]}...")
            
            # 更新连接活动状态
            await update_activity_func(connection_id)
            
            # 发送处理状态
            await self.send_status(websocket, "processing", "正在生成语音...")
            
            # 执行SFT合成
            synthesis_start = time.time()
            chunk_id = 0
            total_audio_duration = 0.0
            
            # 使用CosyVoice进行SFT合成
            for i, j in enumerate(self.cosyvoice.inference_sft(
                sft_request.tts_text, 
                sft_request.spk_id,
                stream=sft_request.stream if hasattr(sft_request, 'stream') else False,
                speed=sft_request.speed if hasattr(sft_request, 'speed') else 1.0
            )):
                # 检查连接是否仍然活跃
                if connection_id not in active_connections:
                    logger.warning(f"⚠️ 连接已断开，停止合成 [{connection_id[:8]}]")
                    return
                
                # 更新活动状态
                await update_activity_func(connection_id)
                
                # 提取音频数据
                # 正确转换音频数据 - 与V1.2版本保持一致
                audio_tensor = j['tts_speech']
                
                # 检查音频张量的有效性
                if audio_tensor.numel() == 0:
                    logger.warning(f"⚠️ 空音频块 {chunk_id}，跳过")
                    continue
                
                # 可选：对最后一小块进行长度检查，避免过短的片段
                # 使用动态最小采样点数：约0.05秒，根据实际采样率计算
                min_samples = int(self.model_sample_rate * 0.05)  # 约0.05秒
                if audio_tensor.shape[-1] < min_samples and chunk_id > 0:
                    logger.info(f"📏 过滤短音频块 {chunk_id} ({audio_tensor.shape[-1]} < {min_samples} 采样点)")
                    # 可以选择跳过这个块，但要小心不要丢失重要音频
                    # continue  # 取消注释此行可跳过短块
                
                # 转换为字节数据
                audio_data = (audio_tensor.numpy() * (2 ** 15)).astype(np.int16).tobytes()
                sample_rate = self.model_sample_rate
                
                # 检测并处理最后一块的尾部杂音
                # 如果是最后一块（通过检查是否是较小的块来判断）
                if audio_tensor.shape[-1] < self.model_sample_rate:  # 小于1秒的块可能是最后一块
                    audio_data = self.clean_audio_tail(audio_data, audio_tensor.shape[-1])
                    logger.info(f"🔧 对音频块 {chunk_id} 进行尾部清理 (原长度: {audio_tensor.shape[-1]} 采样点)")
                
                # 计算这个chunk的音频时长
                num_samples = len(audio_data) // 2  # 16位 = 2字节
                chunk_audio_duration = num_samples / sample_rate
                total_audio_duration += chunk_audio_duration
                
                # 发送音频块
                await self.send_audio_chunk(websocket, audio_data, chunk_id, chunk_audio_duration, sample_rate)
                chunk_id += 1
                
                # 避免阻塞事件循环
                await asyncio.sleep(0.001)
                
                if not (sft_request.stream if hasattr(sft_request, 'stream') else False):
                    break
            
            # 发送合成完成消息
            processing_time = time.time() - start_time
            rtf = processing_time / total_audio_duration if total_audio_duration > 0 else 0.0
            
            final_result = SynthesisResult(
                success=True,
                total_chunks=chunk_id,
                processing_time=processing_time,
                audio_duration=total_audio_duration,
                total_duration=processing_time,
                total_audio_duration=total_audio_duration,
                rtf=rtf
            )
            await self.send_synthesis_complete(websocket, session_id, final_result)
            
            logger.info(f"✅ SFT合成完成 [{connection_id[:8]}]: {processing_time:.2f}s")
            
        except Exception as e:
            logger.error(f"❌ SFT合成失败 [{connection_id[:8]}]: {e}")
            await self.send_error(websocket, f"SFT合成失败: {str(e)}", "SFT_SYNTHESIS_ERROR")
