import time
from dataclasses import dataclass
from typing import Dict, Any, Optional
import websockets


@dataclass
class SynthesisRequest:
    """合成请求基类"""
    type: str
    session_id: str
    text: str = ""  # 添加默认值以支持子类
    stream: bool = True
    speed: float = 1.0
    seed: Optional[int] = None


@dataclass
class QueuedConnection:
    """队列中的连接信息"""
    websocket: websockets.WebSocketServerProtocol
    connection_id: str
    queue_time: float
    queue_position: int


@dataclass
class ConnectionStats:
    """连接统计信息"""
    websocket: websockets.WebSocketServerProtocol
    connection_id: str
    connect_time: float
    last_activity: float
    request_count: int = 0
    total_synthesis_time: float = 0.0


@dataclass
class SFTRequest(SynthesisRequest):
    """预训练音色合成请求"""
    tts_text: str = ""
    spk_id: str = ""


@dataclass
class ZeroShotRequest(SynthesisRequest):
    """零样本克隆请求"""
    prompt_text: str = ""
    prompt_audio: str = ""  # base64编码的音频


@dataclass
class CrossLingualRequest(SynthesisRequest):
    """跨语种合成请求"""
    tts_text: str = ""  # 使用tts_text匹配原始代码
    prompt_audio: str = ""  # base64编码的音频
    spk_id: str = ""


@dataclass
class InstructRequest(SynthesisRequest):
    """指令控制合成请求"""
    tts_text: str = ""  # 使用tts_text匹配原始代码
    instruct_text: str = ""
    spk_id: str = ""


@dataclass
class SynthesisResult:
    """合成结果"""
    success: bool
    audio_data: Optional[bytes] = None
    error_message: Optional[str] = None
    chunk_id: int = 0
    is_final: bool = False
    total_chunks: int = 0
    processing_time: float = 0.0
    audio_duration: float = 0.0
    total_duration: float = 0.0
    total_audio_duration: float = 0.0
    rtf: float = 0.0


@dataclass
class AudioProcessResult:
    """音频处理结果"""
    success: bool
    audio_tensor: Optional[Any] = None
    sample_rate: int = 0
    error_message: Optional[str] = None
    duration: float = 0.0


@dataclass
class ServerConfig:
    """服务器配置"""
    model_dir: str
    max_connections: int = 10
    max_queue_size: int = 20
    queue_timeout: float = 300.0
    connection_timeout: float = 1800.0
    synthesis_timeout: float = 60.0
    heartbeat_interval: float = 30.0
    host: str = "0.0.0.0"
    port: int = 8765
    # 电话系统兼容性配置
    telephony_mode: bool = False
    telephony_codec: str = "ulaw"
    telephony_sample_rate: int = 8000
    # 新增：是否使用原生采样率（避免转换损失）
    use_native_telephony: bool = True


@dataclass
class ServerStats:
    """服务器统计信息"""
    total_connections: int = 0
    total_requests: int = 0
    queue_rejections: int = 0
    timeout_disconnections: int = 0
    start_time: float = 0.0

    def get_uptime(self) -> float:
        if not self.start_time:
            return 0.0
        return time.time() - self.start_time
