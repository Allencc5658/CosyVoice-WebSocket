import base64
import tempfile
import os
from typing import Optional
import numpy as np
import torch

from cosyvoice.utils.file_utils import load_wav
from core.models import AudioProcessResult
from utils.logger import get_logger

logger = get_logger(__name__)


class AudioProcessor:
    """音频处理器 - 支持多格式音频处理"""
    
    def __init__(self):
        self.supported_formats = ['WAV', 'MP3', 'M4A', 'FLAC', 'OGG']
        
    def detect_audio_format(self, audio_bytes: bytes) -> tuple[str, str]:
        """
        检测音频格式
        
        Args:
            audio_bytes: 音频字节数据
            
        Returns:
            tuple: (格式名称, 文件扩展名)
        """
        if len(audio_bytes) < 4:
            return 'unknown', '.wav'
            
        # 根据文件头部检测格式
        if audio_bytes[:4] == b'RIFF':
            return 'WAV', '.wav'
        elif audio_bytes[:3] == b'ID3' or audio_bytes[:2] == b'\xff\xfb':
            return 'MP3', '.mp3'
        elif audio_bytes[:4] == b'ftyp' or audio_bytes[4:8] == b'ftyp':
            return 'M4A/MP4', '.m4a'
        elif b'fLaC' in audio_bytes[:4]:
            return 'FLAC', '.flac'
        elif b'OggS' in audio_bytes[:4]:
            return 'OGG', '.ogg'
        else:
            return 'unknown', '.wav'
    
    def process_audio_base64(self, audio_base64: str, target_sample_rate: int = 16000) -> AudioProcessResult:
        """
        处理Base64编码的音频数据，支持多种格式
        
        Args:
            audio_base64: Base64编码的音频数据
            target_sample_rate: 目标采样率
            
        Returns:
            AudioProcessResult: 处理结果
        """
        temp_audio_path = None
        
        try:
            # 解码Base64数据
            try:
                audio_bytes = base64.b64decode(audio_base64)
            except Exception as e:
                return AudioProcessResult(
                    success=False,
                    error_message=f"Base64解码失败: {e}"
                )
            
            if len(audio_bytes) == 0:
                return AudioProcessResult(
                    success=False,
                    error_message="音频数据为空"
                )
            
            # 检测音频格式
            audio_format, file_extension = self.detect_audio_format(audio_bytes)
            logger.info(f"📂 检测到{audio_format}格式音频，文件大小: {len(audio_bytes)} 字节")
            
            # 保存临时文件
            with tempfile.NamedTemporaryFile(delete=False, suffix=file_extension) as temp_file:
                temp_file.write(audio_bytes)
                temp_audio_path = temp_file.name
            
            try:
                # 使用CosyVoice的音频加载函数处理多种格式并重采样
                audio_tensor = load_wav(temp_audio_path, target_sample_rate)
                
                # 验证音频加载结果
                if audio_tensor is None or audio_tensor.numel() == 0:
                    raise ValueError("音频加载返回空张量")
                
                # 计算音频时长
                duration = audio_tensor.shape[-1] / target_sample_rate
                logger.info(f"✅ 音频加载成功: 形状{audio_tensor.shape}, 时长{duration:.2f}秒")
                
                # 验证音频时长合理性
                if duration < 0.5:
                    logger.warning(f"⚠️ 音频时长过短: {duration:.2f}秒，可能影响效果")
                elif duration > 30.0:
                    logger.warning(f"⚠️ 音频时长过长: {duration:.2f}秒，建议3-10秒")
                
                return AudioProcessResult(
                    success=True,
                    audio_tensor=audio_tensor,
                    sample_rate=target_sample_rate,
                    duration=duration
                )
                
            except Exception as audio_error:
                logger.error(f"❌ 使用load_wav加载失败: {audio_error}")
                
                # 如果专业加载失败，尝试简单的WAV处理作为后备
                if audio_format == 'WAV' and len(audio_bytes) >= 44:
                    logger.info("🔄 尝试简单WAV处理作为后备方案")
                    try:
                        # 跳过WAV头部（44字节）
                        pcm_data = audio_bytes[44:]
                        audio_array = np.frombuffer(pcm_data, dtype=np.int16)
                        audio_tensor = torch.from_numpy(audio_array).unsqueeze(dim=0).float() / (2**15)
                        duration = len(audio_array) / target_sample_rate
                        
                        logger.info(f"✅ 简单WAV处理成功: 时长{duration:.2f}秒")
                        
                        return AudioProcessResult(
                            success=True,
                            audio_tensor=audio_tensor,
                            sample_rate=target_sample_rate,
                            duration=duration
                        )
                        
                    except Exception as wav_error:
                        return AudioProcessResult(
                            success=False,
                            error_message=f"WAV后备处理失败: {wav_error}"
                        )
                else:
                    return AudioProcessResult(
                        success=False,
                        error_message=f"不支持的音频格式或加载失败: {audio_format} - {audio_error}"
                    )
                    
        except Exception as e:
            return AudioProcessResult(
                success=False,
                error_message=f"音频处理异常: {e}"
            )
            
        finally:
            # 清理临时文件
            if temp_audio_path and os.path.exists(temp_audio_path):
                try:
                    os.unlink(temp_audio_path)
                except Exception:
                    pass
    
    def validate_audio_result(self, audio_result: AudioProcessResult) -> AudioProcessResult:
        """
        验证音频处理结果
        
        Args:
            audio_result: 音频处理结果
            
        Returns:
            AudioProcessResult: 验证后的结果
        """
        if not audio_result.success:
            return audio_result
            
        # 检查时长限制
        if audio_result.duration < 0.5:
            logger.error(f"❌ 音频时长过短: {audio_result.duration:.2f}秒")
            return AudioProcessResult(
                success=False,
                error_message=f"音频时长过短: {audio_result.duration:.2f}秒，最少需要0.5秒"
            )
            
        if audio_result.duration > 60.0:
            logger.error(f"❌ 音频时长过长: {audio_result.duration:.2f}秒")
            return AudioProcessResult(
                success=False,
                error_message=f"音频时长过长: {audio_result.duration:.2f}秒，最多支持60秒"
            )
            
        return audio_result
