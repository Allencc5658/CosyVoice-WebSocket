import audioop
import numpy as np
import time
from typing import Optional, Dict, Any
from utils.logger import get_logger

logger = get_logger(__name__)


class DirectTelephonyConverter:
    """直接电话格式转换器 - 避免质量损失的简化方案"""
    
    def __init__(self, config: Dict[str, Any], source_sample_rate: Optional[int] = None):
        self.enabled = config.get('enabled', False)
        self.codec = config.get('codec', 'ulaw')
        self.sample_rate = config.get('sample_rate', 8000)
        
        # 动态获取源采样率，支持24kHz和22.05kHz
        self.source_sample_rate = source_sample_rate or 24000  # 默认使用24kHz
        
        # 转换统计
        self.conversion_count = 0
        self.total_conversion_time = 0.0
        self.total_input_bytes = 0
        self.total_output_bytes = 0
        
        if self.enabled:
            logger.info(f"📞 直接电话转换器已启用: {self.source_sample_rate}Hz → {self.sample_rate}Hz ({self.codec.upper()})")
    
    def convert_to_telephony(self, pcm_data: bytes, chunk_id: int = 0) -> bytes:
        """将高采样率PCM直接转换为8kHz电话格式"""
        if not self.enabled:
            return pcm_data
        
        # 记录转换开始时间
        start_time = time.perf_counter()
        
        try:
            # 1. 下采样：源采样率 → 目标采样率
            audio_array = np.frombuffer(pcm_data, dtype=np.int16)
            
            # 计算下采样比例（动态适应）
            downsample_ratio = self.source_sample_rate / self.sample_rate
            
            # 使用简单的抽取下采样（每隔n个样本取一个）
            indices = np.arange(0, len(audio_array), downsample_ratio).astype(int)
            indices = indices[indices < len(audio_array)]  # 防止越界
            downsampled = audio_array[indices]
            
            # 2. 转换为目标编码格式
            downsampled_bytes = downsampled.astype(np.int16).tobytes()
            
            if self.codec == 'ulaw':
                # 转换为μ-law
                result_data = audioop.lin2ulaw(downsampled_bytes, 2)
                logger.debug(f"🎵 μ-law编码: {len(downsampled_bytes)} PCM字节 → {len(result_data)} μ-law字节")
            elif self.codec == 'alaw':
                # 转换为A-law
                result_data = audioop.lin2alaw(downsampled_bytes, 2)
                logger.debug(f"🎵 A-law编码: {len(downsampled_bytes)} PCM字节 → {len(result_data)} A-law字节")
            else:
                # 保持PCM格式，只是改变采样率
                result_data = downsampled_bytes
                logger.debug(f"🎵 PCM格式: 保持{len(result_data)} PCM字节")
            
            # 计算转换耗时
            conversion_time = (time.perf_counter() - start_time) * 1000  # 转换为毫秒
            
            # 更新统计信息
            self.conversion_count += 1
            self.total_conversion_time += conversion_time
            self.total_input_bytes += len(pcm_data)
            self.total_output_bytes += len(result_data)
            avg_time = self.total_conversion_time / self.conversion_count
            
            # 验证μ-law编码：检查前几个字节
            if self.codec == 'ulaw' and len(result_data) >= 4:
                sample_bytes = [hex(b) for b in result_data[:4]]
                logger.debug(f"🔍 μ-law前4字节: {sample_bytes} (应该和PCM数据不同)")
            
            logger.debug(f"📞 直接转换成功 chunk {chunk_id}: {len(pcm_data)}→{len(result_data)} bytes, {self.source_sample_rate}→{self.sample_rate}Hz ({self.codec.upper()}), 耗时: {conversion_time:.2f}ms (平均: {avg_time:.2f}ms)")
            return result_data
            
        except Exception as e:
            conversion_time = (time.perf_counter() - start_time) * 1000
            logger.error(f"❌ 直接转换失败 chunk {chunk_id}: {e}, 耗时: {conversion_time:.2f}ms")
            return pcm_data
    
    def get_output_sample_rate(self) -> int:
        """获取输出采样率"""
        return self.sample_rate if self.enabled else self.source_sample_rate
    
    def get_output_codec(self) -> str:
        """获取输出编码格式"""
        return self.codec if self.enabled else 'pcm'
    
    def cleanup(self):
        """清理资源并显示统计信息"""
        if self.enabled and self.conversion_count > 0:
            avg_time = self.total_conversion_time / self.conversion_count
            compression_ratio = self.total_output_bytes / self.total_input_bytes if self.total_input_bytes > 0 else 0
            logger.info(f"🧹 直接电话转换器统计: 总转换{self.conversion_count}次, 平均耗时{avg_time:.2f}ms, 压缩比{compression_ratio:.2f}")
        logger.info("🧹 直接电话转换器资源已清理")
    
    def get_stats(self) -> Dict[str, Any]:
        """获取转换器统计信息"""
        avg_time = self.total_conversion_time / self.conversion_count if self.conversion_count > 0 else 0
        compression_ratio = self.total_output_bytes / self.total_input_bytes if self.total_input_bytes > 0 else 0
        
        return {
            'enabled': self.enabled,
            'codec': self.codec,
            'source_sample_rate': self.source_sample_rate,
            'target_sample_rate': self.sample_rate,
            'converter_type': 'direct_python',
            'conversion_count': self.conversion_count,
            'average_conversion_time_ms': round(avg_time, 2),
            'total_input_bytes': self.total_input_bytes,
            'total_output_bytes': self.total_output_bytes,
            'compression_ratio': round(compression_ratio, 3)
        }
