import asyncio
import websockets
import json
import argparse
import logging
import base64
import time
import wave
import threading
from typing import List, Optional
import numpy as np

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

# 尝试导入音频播放库
try:
    import pyaudio
    PYAUDIO_AVAILABLE = True
except ImportError:
    PYAUDIO_AVAILABLE = False
    logger.warning("PyAudio not available. Real-time playback will be disabled.")

try:
    import sounddevice as sd
    SOUNDDEVICE_AVAILABLE = True
except ImportError:
    SOUNDDEVICE_AVAILABLE = False
    logger.warning("SoundDevice not available. Alternative playback method disabled.")

class CosyVoiceWebSocketClient:
    def __init__(self, uri: str, enable_realtime_playback: bool = False, sample_rate: int = 24000):
        """
        初始化WebSocket客户端
        
        Args:
            uri: WebSocket服务器地址
            enable_realtime_playback: 是否启用实时播放
            sample_rate: 音频采样率 (默认24kHz，CosyVoice2的标准采样率)
        """
        self.uri = uri
        self.websocket = None
        self.connection_id = None
        self.audio_chunks: List[bytes] = []
        self.is_receiving = False
        self.session_id = None
        
        # 实时播放相关属性
        self.enable_realtime_playback = enable_realtime_playback and (PYAUDIO_AVAILABLE or SOUNDDEVICE_AVAILABLE)
        self.sample_rate = sample_rate
        self.audio_stream = None
        self.playback_buffer = []
        self.playback_thread = None
        self.playback_stop_event = threading.Event()
        
        if self.enable_realtime_playback:
            self._init_audio_playback()
    
    def _init_audio_playback(self):
        """初始化音频播放"""
        try:
            if PYAUDIO_AVAILABLE:
                self.pa = pyaudio.PyAudio()
                self.audio_stream = self.pa.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=self.sample_rate,
                    output=True,
                    frames_per_buffer=1024
                )
                logger.info("PyAudio playback initialized")
            elif SOUNDDEVICE_AVAILABLE:
                logger.info("SoundDevice playback initialized")
            else:
                logger.warning("No audio playback library available")
                self.enable_realtime_playback = False
        except Exception as e:
            logger.error(f"Failed to initialize audio playback: {e}")
            self.enable_realtime_playback = False
    
    def _play_audio_chunk(self, audio_data: bytes):
        """播放音频块"""
        try:
            if PYAUDIO_AVAILABLE and self.audio_stream:
                self.audio_stream.write(audio_data)
            elif SOUNDDEVICE_AVAILABLE:
                # 转换为numpy数组
                audio_array = np.frombuffer(audio_data, dtype=np.int16).astype(np.float32) / 32768.0
                sd.play(audio_array, samplerate=self.sample_rate, blocking=False)
        except Exception as e:
            logger.error(f"Failed to play audio chunk: {e}")
    
    def _cleanup_audio_playback(self):
        """清理音频播放资源"""
        try:
            if PYAUDIO_AVAILABLE and self.audio_stream:
                self.audio_stream.stop_stream()
                self.audio_stream.close()
                self.pa.terminate()
            elif SOUNDDEVICE_AVAILABLE:
                sd.stop()
        except Exception as e:
            logger.error(f"Error cleaning up audio playback: {e}")
        
        if self.playback_thread and self.playback_thread.is_alive():
            self.playback_stop_event.set()
            self.playback_thread.join(timeout=1.0)
        
    async def connect(self):
        """连接到WebSocket服务器"""
        try:
            self.websocket = await websockets.connect(
                self.uri,
                ping_interval=20,
                ping_timeout=10,
                max_size=10 * 1024 * 1024  # 10MB
            )
            logger.info(f"Connected to {self.uri}")
            
            # 等待连接确认消息
            welcome_msg = await self.websocket.recv()
            welcome_data = json.loads(welcome_msg)
            
            if welcome_data.get('type') == 'connection_established':
                self.connection_id = welcome_data.get('connection_id')
                supported_modes = welcome_data.get('supported_modes', [])
                available_speakers = welcome_data.get('available_speakers', [])
                logger.info(f"Connection established. ID: {self.connection_id}")
                logger.info(f"Supported modes: {supported_modes}")
                if available_speakers:
                    logger.info(f"Available speakers: {available_speakers}")
                else:
                    logger.warning("No speaker list received from server")
                return True
            else:
                logger.error("Unexpected welcome message format")
                return False
                
        except Exception as e:
            logger.error(f"Failed to connect: {e}")
            return False
    
    async def disconnect(self):
        """断开连接"""
        # 清理音频播放资源
        if self.enable_realtime_playback:
            self._cleanup_audio_playback()
        
        if self.websocket:
            await self.websocket.close()
            logger.info("Disconnected from server")
    
    def load_audio_file(self, file_path: str) -> str:
        """
        加载音频文件并转换为base64编码
        
        Args:
            file_path: 音频文件路径
            
        Returns:
            base64编码的音频数据
        """
        try:
            with wave.open(file_path, 'rb') as wav_file:
                # 获取音频参数
                frames = wav_file.readframes(wav_file.getnframes())
                sample_rate = wav_file.getframerate()
                channels = wav_file.getnchannels()
                sample_width = wav_file.getsampwidth()
                
                logger.info(f"Audio file info: {sample_rate}Hz, {channels} channels, {sample_width} bytes per sample")
                
                # 转换为numpy数组
                if sample_width == 2:  # 16-bit
                    audio_data = np.frombuffer(frames, dtype=np.int16)
                elif sample_width == 4:  # 32-bit
                    audio_data = np.frombuffer(frames, dtype=np.int32)
                    # 转换为16-bit
                    audio_data = (audio_data / (2**15)).astype(np.int16)
                else:
                    raise ValueError(f"Unsupported sample width: {sample_width}")
                
                # 如果是立体声，转换为单声道
                if channels == 2:
                    audio_data = audio_data.reshape(-1, 2).mean(axis=1).astype(np.int16)
                
                # 重采样到16kHz（简单实现，实际应用中应使用专业的重采样库）
                if sample_rate != 16000:
                    logger.warning(f"Audio sample rate is {sample_rate}Hz, should be 16000Hz for best results")
                
                return base64.b64encode(audio_data.tobytes()).decode('utf-8')
                
        except Exception as e:
            logger.error(f"Failed to load audio file {file_path}: {e}")
            return None
    
    async def send_sft_request(self, tts_text: str, spk_id: str = "中文女", stream: bool = True, speed: float = 1.0):
        """
        发送SFT合成请求
        
        Args:
            tts_text: 要合成的文本
            spk_id: 说话人ID
            stream: 是否流式输出
            speed: 语速
        """
        if not self.websocket:
            logger.error("Not connected to server")
            return False
        
        request = {
            "type": "sft",
            "session_id": f"sft_{int(time.time())}",
            "tts_text": tts_text,
            "spk_id": spk_id,
            "stream": stream,
            "speed": speed
        }
        
        try:
            await self.websocket.send(json.dumps(request))
            logger.info(f"Sent SFT request: {tts_text[:50]}...")
            self.session_id = request["session_id"]
            return True
        except Exception as e:
            logger.error(f"Failed to send SFT request: {e}")
            return False
    
    async def send_zero_shot_request(self, tts_text: str, prompt_text: str, prompt_audio_file: str, 
                                   stream: bool = True, speed: float = 1.0):
        """
        发送零样本克隆请求
        
        Args:
            tts_text: 要合成的文本
            prompt_text: 提示文本
            prompt_audio_file: 提示音频文件路径
            stream: 是否流式输出
            speed: 语速
        """
        if not self.websocket:
            logger.error("Not connected to server")
            return False
        
        # 加载音频文件
        prompt_audio_base64 = self.load_audio_file(prompt_audio_file)
        if not prompt_audio_base64:
            return False
        
        request = {
            "type": "zero_shot",
            "session_id": f"zero_shot_{int(time.time())}",
            "tts_text": tts_text,
            "prompt_text": prompt_text,
            "prompt_audio": prompt_audio_base64,
            "stream": stream,
            "speed": speed
        }
        
        try:
            await self.websocket.send(json.dumps(request))
            logger.info(f"Sent zero-shot request: {tts_text[:50]}...")
            self.session_id = request["session_id"]
            return True
        except Exception as e:
            logger.error(f"Failed to send zero-shot request: {e}")
            return False
    
    async def send_cross_lingual_request(self, tts_text: str, prompt_audio_file: str, 
                                       stream: bool = True, speed: float = 1.0):
        """
        发送跨语种合成请求
        
        Args:
            tts_text: 要合成的文本
            prompt_audio_file: 提示音频文件路径
            stream: 是否流式输出
            speed: 语速
        """
        if not self.websocket:
            logger.error("Not connected to server")
            return False
        
        # 加载音频文件
        prompt_audio_base64 = self.load_audio_file(prompt_audio_file)
        if not prompt_audio_base64:
            return False
        
        request = {
            "type": "cross_lingual",
            "session_id": f"cross_lingual_{int(time.time())}",
            "tts_text": tts_text,
            "prompt_audio": prompt_audio_base64,
            "stream": stream,
            "speed": speed
        }
        
        try:
            await self.websocket.send(json.dumps(request))
            logger.info(f"Sent cross-lingual request: {tts_text[:50]}...")
            self.session_id = request["session_id"]
            return True
        except Exception as e:
            logger.error(f"Failed to send cross-lingual request: {e}")
            return False
    
    async def send_instruct_request(self, tts_text: str, instruct_text: str, spk_id: str = "中文女", 
                                  stream: bool = True, speed: float = 1.0):
        """
        发送指令控制合成请求
        
        Args:
            tts_text: 要合成的文本
            instruct_text: 指令文本
            spk_id: 说话人ID
            stream: 是否流式输出
            speed: 语速
        """
        if not self.websocket:
            logger.error("Not connected to server")
            return False
        
        request = {
            "type": "instruct",
            "session_id": f"instruct_{int(time.time())}",
            "tts_text": tts_text,
            "spk_id": spk_id,
            "instruct_text": instruct_text,
            "stream": stream,
            "speed": speed
        }
        
        try:
            await self.websocket.send(json.dumps(request))
            logger.info(f"Sent instruct request: {tts_text[:50]}...")
            self.session_id = request["session_id"]
            return True
        except Exception as e:
            logger.error(f"Failed to send instruct request: {e}")
            return False
    
    async def receive_audio_stream(self, output_file: str = None):
        """
        接收流式音频数据
        
        Args:
            output_file: 输出音频文件路径，如果为None则不保存文件
        """
        if not self.websocket:
            logger.error("Not connected to server")
            return
        
        self.audio_chunks = []
        self.is_receiving = True
        total_chunks = 0
        total_client_audio_duration = 0.0  # 客户端计算的音频时长
        client_start_time = time.time()
        
        try:
            async for message in self.websocket:
                data = json.loads(message)
                message_type = data.get('type')
                
                if message_type == 'audio_chunk':
                    chunk_id = data.get('chunk_id')
                    audio_base64 = data.get('audio_data')
                    is_final = data.get('is_final', False)
                    server_audio_duration = data.get('audio_duration', 0.0)  # 服务端提供的时长
                    sample_rate = data.get('sample_rate', 24000)  # 使用24kHz作为默认值
                    codec = data.get('codec', 'pcm')  # 获取音频编码格式
                    
                    # 解码音频数据
                    audio_data = base64.b64decode(audio_base64)
                    self.audio_chunks.append(audio_data)
                    total_chunks += 1
                    
                    # 根据编码格式计算音频时长
                    if codec == 'ulaw' or codec == 'alaw':
                        # μ-law/A-law每样本1字节
                        num_samples = len(audio_data)
                        bytes_per_sample = 1
                    else:
                        # PCM 16位每样本2字节
                        num_samples = len(audio_data) // 2
                        bytes_per_sample = 2
                    
                    client_chunk_duration = num_samples / sample_rate
                    total_client_audio_duration += client_chunk_duration
                    
                    logger.info(f"Received audio chunk {chunk_id} ({codec.upper()}@{sample_rate}Hz), size: {len(audio_data)} bytes")
                    logger.info(f"  Server duration: {server_audio_duration:.3f}s, Client duration: {client_chunk_duration:.3f}s")
                    
                    # 检查时长差异
                    if abs(server_audio_duration - client_chunk_duration) > 0.001:
                        logger.warning(f"Duration mismatch in chunk {chunk_id}: server={server_audio_duration:.3f}s, client={client_chunk_duration:.3f}s")
                    
                    # 保存编码格式信息供后续使用
                    if not hasattr(self, 'audio_codec'):
                        self.audio_codec = codec
                        self.audio_sample_rate = sample_rate
                    
                    # 实时播放音频块
                    if self.enable_realtime_playback:
                        try:
                            self._play_audio_chunk(audio_data)
                        except Exception as e:
                            logger.warning(f"Failed to play audio chunk {chunk_id}: {e}")
                    
                    
                elif message_type == 'synthesis_complete':
                    session_id = data.get('session_id')
                    total_chunks_reported = data.get('total_chunks')
                    total_duration = data.get('total_duration')
                    total_audio_duration = data.get('total_audio_duration', 0.0)
                    rtf = data.get('rtf', 0.0)
                    
                    # 客户端计算处理时长和RTF
                    client_total_duration = time.time() - client_start_time
                    client_rtf = client_total_duration / total_client_audio_duration if total_client_audio_duration > 0 else 0.0
                    
                    logger.info(f"✅ Synthesis complete for session {session_id}")
                    logger.info(f"📊 Chunks: {total_chunks_reported}, Audio duration: {total_audio_duration:.2f}s")
                    logger.info(f"🔄 Server: Processing {total_duration:.2f}s, RTF {rtf:.2f}")
                    logger.info(f"🔄 Client: Processing {client_total_duration:.2f}s, RTF {client_rtf:.2f}")
                    logger.info(f"📏 Audio duration - Server: {total_audio_duration:.2f}s, Client: {total_client_audio_duration:.2f}s")
                    
                    # 检查音频时长差异
                    if abs(total_audio_duration - total_client_audio_duration) > 0.01:
                        logger.warning(f"⚠️ Total audio duration mismatch: server={total_audio_duration:.2f}s, client={total_client_audio_duration:.2f}s")
                    
                    # 保存音频文件
                    if output_file and self.audio_chunks:
                        self.save_audio_file(output_file)
                    
                    self.is_receiving = False
                    break
                    
                elif message_type == 'error':
                    error_code = data.get('error_code')
                    error_message = data.get('message')
                    logger.error(f"Server error {error_code}: {error_message}")
                    self.is_receiving = False
                    break
                    
        except Exception as e:
            logger.error(f"Error receiving audio stream: {e}")
            self.is_receiving = False
    
    def save_audio_file(self, output_file: str, sample_rate: int = 24000):
        """
        保存音频文件
        
        Args:
            output_file: 输出文件路径
            sample_rate: 音频采样率 (默认24kHz)
            
        文件命名规则:
        - xxx.wav 或 xxx_pcm.wav -> PCM WAV格式
        - xxx_ulaw.wav -> μ-law WAV格式  
        - xxx_alaw.wav -> A-law WAV格式
        - xxx.ulaw -> 原始μ-law数据
        - xxx.alaw -> 原始A-law数据
        """
        if not self.audio_chunks:
            logger.warning("No audio data to save")
            return
        
        try:
            # 合并所有音频块
            combined_audio = b''.join(self.audio_chunks)
            
            # 获取音频格式信息
            codec = getattr(self, 'audio_codec', 'pcm')
            actual_sample_rate = getattr(self, 'audio_sample_rate', sample_rate)
            
            logger.info(f"Saving audio file: {output_file} (source: {codec.upper()}, {actual_sample_rate}Hz)")
            
            # 解析文件名和期望的输出格式
            save_format = self._parse_output_format(output_file)
            logger.info(f"Detected save format: {save_format}")
            
            if codec in ['ulaw', 'alaw']:
                # 源数据是电话格式
                self._save_telephony_audio(output_file, combined_audio, codec, actual_sample_rate, save_format)
            else:
                # 源数据是PCM格式
                self._save_pcm_audio(output_file, combined_audio, actual_sample_rate, save_format)
                
        except Exception as e:
            logger.error(f"Failed to save audio file: {e}")
    
    def _parse_output_format(self, output_file: str) -> str:
        """
        根据文件名解析期望的输出格式
        
        Returns:
            'pcm_wav': PCM WAV格式
            'ulaw_wav': μ-law WAV格式
            'alaw_wav': A-law WAV格式  
            'raw_ulaw': 原始μ-law数据
            'raw_alaw': 原始A-law数据
        """
        filename_lower = output_file.lower()
        
        if filename_lower.endswith('_ulaw.wav'):
            return 'ulaw_wav'
        elif filename_lower.endswith('_alaw.wav'):
            return 'alaw_wav'
        elif filename_lower.endswith('.ulaw'):
            return 'raw_ulaw'
        elif filename_lower.endswith('.alaw'):
            return 'raw_alaw'
        elif filename_lower.endswith('.wav'):
            return 'pcm_wav'  # 默认WAV格式为PCM
        else:
            # 根据当前音频格式推断
            codec = getattr(self, 'audio_codec', 'pcm')
            if codec == 'ulaw':
                return 'raw_ulaw'
            elif codec == 'alaw':
                return 'raw_alaw'
            else:
                return 'pcm_wav'
    
    def _save_pcm_audio(self, output_file: str, audio_data: bytes, sample_rate: int, save_format: str):
        """保存PCM格式音频到指定格式"""
        import audioop
        
        if save_format == 'pcm_wav':
            # 保存为标准PCM WAV
            audio_array = np.frombuffer(audio_data, dtype=np.int16)
            with wave.open(output_file, 'wb') as wav_file:
                wav_file.setnchannels(1)  # 单声道
                wav_file.setsampwidth(2)  # 16-bit
                wav_file.setframerate(sample_rate)
                wav_file.writeframes(audio_data)
            
            duration = len(audio_array) / sample_rate
            logger.info(f"PCM WAV audio saved to {output_file}, duration: {duration:.2f}s")
            
        elif save_format == 'ulaw_wav':
            # 转换PCM到μ-law并保存为WAV
            ulaw_data = audioop.lin2ulaw(audio_data, 2)
            self._save_telephony_wav(output_file, ulaw_data, 'ulaw', sample_rate)
            
        elif save_format == 'alaw_wav':
            # 转换PCM到A-law并保存为WAV
            alaw_data = audioop.lin2alaw(audio_data, 2)
            self._save_telephony_wav(output_file, alaw_data, 'alaw', sample_rate)
            
        elif save_format == 'raw_ulaw':
            # 转换PCM到原始μ-law
            ulaw_data = audioop.lin2ulaw(audio_data, 2)
            with open(output_file, 'wb') as f:
                f.write(ulaw_data)
            duration = len(ulaw_data) / sample_rate
            logger.info(f"Raw μ-law audio saved to {output_file}, duration: {duration:.2f}s")
            
        elif save_format == 'raw_alaw':
            # 转换PCM到原始A-law
            alaw_data = audioop.lin2alaw(audio_data, 2)
            with open(output_file, 'wb') as f:
                f.write(alaw_data)
            duration = len(alaw_data) / sample_rate
            logger.info(f"Raw A-law audio saved to {output_file}, duration: {duration:.2f}s")
            
        else:
            raise ValueError(f"Unsupported save format: {save_format}")
    
    def _save_telephony_audio(self, output_file: str, audio_data: bytes, codec: str, sample_rate: int, save_format: str):
        """保存电话格式音频到指定格式"""
        import audioop
        
        if save_format == 'pcm_wav':
            # 转换μ-law/A-law到PCM WAV
            if codec == 'ulaw':
                pcm_data = audioop.ulaw2lin(audio_data, 2)
            elif codec == 'alaw':
                pcm_data = audioop.alaw2lin(audio_data, 2)
            else:
                raise ValueError(f"Unknown codec: {codec}")
            
            audio_array = np.frombuffer(pcm_data, dtype=np.int16)
            with wave.open(output_file, 'wb') as wav_file:
                wav_file.setnchannels(1)  # 单声道
                wav_file.setsampwidth(2)  # 16-bit
                wav_file.setframerate(sample_rate)
                wav_file.writeframes(pcm_data)
            
            duration = len(audio_array) / sample_rate
            logger.info(f"Converted {codec.upper()} to PCM WAV: {output_file}, duration: {duration:.2f}s")
            
        elif save_format == 'ulaw_wav':
            if codec == 'ulaw':
                # 直接保存为μ-law WAV
                self._save_telephony_wav(output_file, audio_data, 'ulaw', sample_rate)
            else:
                # 先转换为PCM，再转换为μ-law WAV
                pcm_data = audioop.alaw2lin(audio_data, 2)
                ulaw_data = audioop.lin2ulaw(pcm_data, 2)
                self._save_telephony_wav(output_file, ulaw_data, 'ulaw', sample_rate)
                
        elif save_format == 'alaw_wav':
            if codec == 'alaw':
                # 直接保存为A-law WAV
                self._save_telephony_wav(output_file, audio_data, 'alaw', sample_rate)
            else:
                # 先转换为PCM，再转换为A-law WAV
                pcm_data = audioop.ulaw2lin(audio_data, 2)
                alaw_data = audioop.lin2alaw(pcm_data, 2)
                self._save_telephony_wav(output_file, alaw_data, 'alaw', sample_rate)
                
        elif save_format == 'raw_ulaw':
            if codec == 'ulaw':
                # 直接保存原始μ-law
                with open(output_file, 'wb') as f:
                    f.write(audio_data)
                duration = len(audio_data) / sample_rate
                logger.info(f"Raw μ-law audio saved to {output_file}, duration: {duration:.2f}s")
            else:
                # 转换A-law到μ-law
                pcm_data = audioop.alaw2lin(audio_data, 2)
                ulaw_data = audioop.lin2ulaw(pcm_data, 2)
                with open(output_file, 'wb') as f:
                    f.write(ulaw_data)
                duration = len(ulaw_data) / sample_rate
                logger.info(f"Converted A-law to μ-law: {output_file}, duration: {duration:.2f}s")
                
        elif save_format == 'raw_alaw':
            if codec == 'alaw':
                # 直接保存原始A-law
                with open(output_file, 'wb') as f:
                    f.write(audio_data)
                duration = len(audio_data) / sample_rate
                logger.info(f"Raw A-law audio saved to {output_file}, duration: {duration:.2f}s")
            else:
                # 转换μ-law到A-law
                pcm_data = audioop.ulaw2lin(audio_data, 2)
                alaw_data = audioop.lin2alaw(pcm_data, 2)
                with open(output_file, 'wb') as f:
                    f.write(alaw_data)
                duration = len(alaw_data) / sample_rate
                logger.info(f"Converted μ-law to A-law: {output_file}, duration: {duration:.2f}s")
                
        else:
            raise ValueError(f"Unsupported save format: {save_format}")
    
    def _save_telephony_wav(self, output_file: str, audio_data: bytes, codec: str, sample_rate: int):
        """保存为μ-law/A-law WAV格式"""
        import struct
        
        # 创建WAV头部
        data_size = len(audio_data)
        file_size = 36 + data_size
        
        # 音频格式码
        format_code = 7 if codec == 'ulaw' else 6  # 7=μ-law, 6=A-law
        
        # 构建WAV头部
        wav_header = struct.pack(
            '<4sI4s4sIHHIIHH4sI',
            b'RIFF',           # ChunkID
            file_size,         # ChunkSize
            b'WAVE',           # Format
            b'fmt ',           # Subchunk1ID
            16,                # Subchunk1Size (PCM)
            format_code,       # AudioFormat (7=μ-law, 6=A-law)
            1,                 # NumChannels
            sample_rate,       # SampleRate
            sample_rate,       # ByteRate (μ-law/A-law每样本1字节)
            1,                 # BlockAlign
            8,                 # BitsPerSample (μ-law/A-law是8位)
            b'data',           # Subchunk2ID
            data_size          # Subchunk2Size
        )
        
        # 写入文件
        with open(output_file, 'wb') as f:
            f.write(wav_header)
            f.write(audio_data)
        
        duration = len(audio_data) / sample_rate
        logger.info(f"{codec.upper()} WAV audio saved to {output_file}, duration: {duration:.2f}s")

async def main():
    parser = argparse.ArgumentParser(description='CosyVoice WebSocket Client')
    parser.add_argument('--uri', type=str, default='ws://localhost:8765', 
                       help='WebSocket server URI')
    parser.add_argument('--mode', type=str, required=True,
                       choices=['sft', 'zero_shot', 'cross_lingual', 'instruct'],
                       help='Synthesis mode')
    parser.add_argument('--tts_text', type=str, required=True,
                       help='Text to synthesize')
    parser.add_argument('--output', type=str, default='output.wav',
                       help='Output audio file path')
    parser.add_argument('--spk_id', type=str, default='中文女',
                       help='Speaker ID for SFT and instruct modes')
    parser.add_argument('--prompt_text', type=str, default='',
                       help='Prompt text for zero-shot mode')
    parser.add_argument('--prompt_audio', type=str, default='',
                       help='Prompt audio file for zero-shot and cross-lingual modes')
    parser.add_argument('--instruct_text', type=str, default='',
                       help='Instruction text for instruct mode')
    parser.add_argument('--speed', type=float, default=1.0,
                       help='Speech speed')
    parser.add_argument('--stream', action='store_true', default=True,
                       help='Enable streaming mode')
    parser.add_argument('--realtime_play', action='store_true', default=False,
                       help='Enable real-time audio playback')
    parser.add_argument('--sample_rate', type=int, default=24000,
                       help='Audio sample rate for playback (default: 24kHz)')
    
    args = parser.parse_args()
    
    # 创建客户端
    client = CosyVoiceWebSocketClient(
        uri=args.uri, 
        enable_realtime_playback=args.realtime_play,
        sample_rate=args.sample_rate
    )
    
    try:
        # 连接服务器
        if not await client.connect():
            return
        
        # 根据模式发送请求
        success = False
        if args.mode == 'sft':
            success = await client.send_sft_request(
                tts_text=args.tts_text,
                spk_id=args.spk_id,
                stream=args.stream,
                speed=args.speed
            )
        elif args.mode == 'zero_shot':
            if not args.prompt_text or not args.prompt_audio:
                logger.error("Zero-shot mode requires --prompt_text and --prompt_audio")
                return
            success = await client.send_zero_shot_request(
                tts_text=args.tts_text,
                prompt_text=args.prompt_text,
                prompt_audio_file=args.prompt_audio,
                stream=args.stream,
                speed=args.speed
            )
        elif args.mode == 'cross_lingual':
            if not args.prompt_audio:
                logger.error("Cross-lingual mode requires --prompt_audio")
                return
            success = await client.send_cross_lingual_request(
                tts_text=args.tts_text,
                prompt_audio_file=args.prompt_audio,
                stream=args.stream,
                speed=args.speed
            )
        elif args.mode == 'instruct':
            if not args.instruct_text:
                logger.error("Instruct mode requires --instruct_text")
                return
            success = await client.send_instruct_request(
                tts_text=args.tts_text,
                instruct_text=args.instruct_text,
                spk_id=args.spk_id,
                stream=args.stream,
                speed=args.speed
            )
        
        if success:
            # 接收音频流
            await client.receive_audio_stream(args.output)
        
    except KeyboardInterrupt:
        logger.info("Client interrupted by user")
    finally:
        await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
