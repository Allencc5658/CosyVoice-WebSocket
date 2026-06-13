import asyncio
import time
from typing import Dict, Any
import numpy as np

import websockets

from handlers.base_handler import BaseHandler
from core.models import CrossLingualRequest, SynthesisResult
from core.audio_processor import AudioProcessor
from utils.logger import get_logger

logger = get_logger(__name__)


class CrossLingualHandler(BaseHandler):
    """跨语种语音合成处理器"""
    
    def __init__(self, cosyvoice_model, synthesis_timeout: float = 60.0, telephony_config: Dict[str, Any] = None):
        super().__init__(cosyvoice_model, synthesis_timeout, telephony_config)
    
    async def process_request(self, websocket: websockets.WebSocketServerProtocol, 
                            request_data: Dict[str, Any], session_id: str, 
                            connection_id: str, active_connections: Dict[str, Any],
                            update_activity_func) -> None:
        """处理跨语种合成请求"""
        start_time = time.time()
        
        try:
            # 解析请求参数
            cross_lingual_request = CrossLingualRequest(**request_data)
            logger.info(f"🌍 跨语种合成 [{connection_id[:8]}]: {cross_lingual_request.tts_text[:50]}...")
            
            # 更新连接活动状态
            await update_activity_func(connection_id)
            
            # 发送处理状态
            await self.send_status(websocket, "processing", "正在处理参考音频...")
            
            # 处理参考音频
            audio_processor = AudioProcessor()
            audio_result = audio_processor.process_audio_base64(cross_lingual_request.prompt_audio)
            
            if not audio_result.success:
                await self.send_error(websocket, "AUDIO_PROCESSING_ERROR", 
                                     f"音频处理失败: {audio_result.error_message}")
                return
            
            # 发送处理状态
            await self.send_status(websocket, "processing", "正在生成语音...")
            
            # 执行跨语种合成
            synthesis_start = time.time()
            total_chunks = 0
            total_audio_duration = 0.0
            
            # 使用CosyVoice进行跨语种合成
            for i, j in enumerate(self.cosyvoice.inference_cross_lingual(
                cross_lingual_request.tts_text, 
                audio_result.audio_tensor,
                stream=hasattr(cross_lingual_request, 'stream') and cross_lingual_request.stream,
                speed=getattr(cross_lingual_request, 'speed', 1.0)
            )):
                if i == 0:
                    synthesis_time = time.time() - synthesis_start
                    logger.info(f"⚡ 跨语种合成完成 [{connection_id[:8]}]: {synthesis_time:.2f}s")
                
                # 转换音频数据为字节
                audio_data = (j['tts_speech'].numpy() * (2 ** 15)).astype(np.int16).tobytes()
                chunk_audio_duration = j['tts_speech'].shape[-1] / self.model_sample_rate
                total_audio_duration += chunk_audio_duration
                total_chunks = i + 1
                
                await self.send_audio_chunk(websocket, audio_data, i, chunk_audio_duration, self.model_sample_rate)
                
                # 更新连接活动状态
                await update_activity_func(connection_id)
                
                if not (hasattr(cross_lingual_request, 'stream') and cross_lingual_request.stream):
                    break
            
            # 发送合成完成消息
            total_processing_time = time.time() - start_time
            rtf = total_processing_time / total_audio_duration if total_audio_duration > 0 else 0.0
            
            synthesis_result = SynthesisResult(
                success=True,
                total_chunks=total_chunks,
                processing_time=total_processing_time,
                audio_duration=total_audio_duration,
                total_duration=total_processing_time,
                total_audio_duration=total_audio_duration,
                rtf=rtf
            )
            await self.send_synthesis_complete(websocket, session_id, synthesis_result)
                    
        except Exception as e:
            error_msg = f"跨语种合成失败: {str(e)}"
            logger.error(f"❌ 跨语种合成失败 [{connection_id[:8]}]: {str(e)}")
            await self.send_error(websocket, error_msg, "CROSS_LINGUAL_SYNTHESIS_ERROR")
        finally:
            total_time = time.time() - start_time
            logger.info(f"🏁 跨语种请求完成 [{connection_id[:8]}]: 总耗时 {total_time:.2f}s")
