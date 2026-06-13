import asyncio
import time
from typing import Dict, Any

import websockets

from handlers.base_handler import BaseHandler
from core.models import ZeroShotRequest, SynthesisResult
from core.audio_processor import AudioProcessor
from utils.logger import get_logger

logger = get_logger(__name__)


class ZeroShotHandler(BaseHandler):
    """Zero-shot语音克隆处理器"""
    
    def __init__(self, cosyvoice_model, synthesis_timeout: float = 60.0, telephony_config: Dict[str, Any] = None):
        super().__init__(cosyvoice_model, synthesis_timeout, telephony_config)
    
    async def process_request(self, websocket: websockets.WebSocketServerProtocol, 
                            request_data: Dict[str, Any], session_id: str, 
                            connection_id: str, active_connections: Dict[str, Any],
                            update_activity_func) -> None:
        """处理零样本克隆请求"""
        start_time = time.time()
        
        try:
            # 更新活跃时间
            await update_activity_func(connection_id)
            
            # 解析请求参数
            tts_text = request_data.get('tts_text', '')
            prompt_text = request_data.get('prompt_text', '')
            prompt_audio_base64 = request_data.get('prompt_audio', '')
            stream = request_data.get('stream', True)
            speed = request_data.get('speed', 1.0)
            seed = request_data.get('seed', None)
            
            # 验证必需参数
            if not all([tts_text, prompt_text, prompt_audio_base64]):
                await self.send_error(websocket, "tts_text, prompt_text, and prompt_audio are required", "MISSING_PARAMETER")
                return
            
            # 设置随机种子
            self.set_random_seed(seed)
            
            # 处理音频数据
            try:
                audio_processor = AudioProcessor()
                audio_result = audio_processor.process_audio_base64(prompt_audio_base64, 16000)
                
                if not audio_result.success:
                    await self.send_error(websocket, audio_result.error_message, "INVALID_AUDIO")
                    return
                
                logger.info(f"🎤 处理Zero-shot请求 [{connection_id[:8]}]: \"{tts_text[:30]}...\"")
                logger.info(f"📝 参考文本: \"{prompt_text}\"")
                logger.info(f"🎵 音频时长: {audio_result.duration:.2f}秒")
                
            except ValueError as e:
                await self.send_error(websocket, str(e), "INVALID_AUDIO")
                return
            
            # 执行合成
            try:
                synthesis_task = asyncio.create_task(
                    self.run_synthesis_with_timeout(
                        self.cosyvoice.inference_zero_shot(
                            tts_text, prompt_text, audio_result.audio_tensor, 
                            stream=stream, speed=speed
                        ),
                        websocket, session_id, connection_id, active_connections
                    )
                )
                
                result = await asyncio.wait_for(synthesis_task, timeout=self.synthesis_timeout)
                total_duration = time.time() - start_time
                
                # 计算RTF
                rtf = total_duration / result.total_audio_duration if result.total_audio_duration > 0 else 0.0
                
                # 更新结果
                final_result = SynthesisResult(
                    success=True,
                    total_chunks=result.total_chunks,
                    processing_time=total_duration,
                    audio_duration=result.total_audio_duration,
                    total_duration=total_duration,
                    total_audio_duration=result.total_audio_duration,
                    rtf=rtf
                )
                
                # 发送完成通知
                await self.send_synthesis_complete(websocket, session_id, final_result)
                
                # 更新统计
                if connection_id in active_connections:
                    active_connections[connection_id].total_synthesis_time += total_duration
                
                logger.info(f"✅ Zero-shot合成完成 [{connection_id[:8]}]: {result.total_chunks}块, "
                          f"处理{total_duration:.2f}s, 音频{result.total_audio_duration:.2f}s, RTF={rtf:.2f}")
                
            except asyncio.TimeoutError:
                logger.warning(f"⏰ Zero-shot合成超时 [{connection_id[:8]}]: {self.synthesis_timeout}s")
                await self.send_error(websocket, f"合成超时 ({self.synthesis_timeout}秒)", "SYNTHESIS_TIMEOUT")
                synthesis_task.cancel()
                
        except Exception as e:
            logger.error(f"❌ Zero-shot请求处理错误 [{connection_id[:8]}]: {e}")
            await self.send_error(websocket, str(e), "SYNTHESIS_ERROR")
        finally:
            # 内存清理
            self.cleanup_gpu_memory()
            # 清理电话转换器（如果有错误）
            if 'e' in locals():
                self.cleanup_telephony_converter()
