import os
import sys
import json
import argparse
import asyncio
import time
import websockets
from typing import Dict, Any

# 添加 CosyVoice 项目路径。默认假设本目录位于 CosyVoice/runtime/python/websocket，
# 也可以通过 COSYVOICE_ROOT 指向一个独立的 CosyVoice checkout。
ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
COSYVOICE_ROOT = os.environ.get("COSYVOICE_ROOT")
if COSYVOICE_ROOT:
    COSYVOICE_ROOT = os.path.abspath(COSYVOICE_ROOT)
else:
    COSYVOICE_ROOT = os.path.abspath(os.path.join(ROOT_DIR, "../../.."))

sys.path.append(COSYVOICE_ROOT)
sys.path.append(os.path.join(COSYVOICE_ROOT, "third_party", "Matcha-TTS"))

# 导入模块
from cosyvoice.cli.cosyvoice import CosyVoice, CosyVoice2
from core.models import ServerConfig
from core.connection_manager import ConnectionManager
from core.audio_processor import AudioProcessor
from handlers.zero_shot_handler import ZeroShotHandler
from handlers.sft_handler import SFTHandler
from handlers.cross_lingual_handler import CrossLingualHandler
from handlers.instruct_handler import InstructHandler
from utils.logger import setup_logger, get_logger

# 设置日志
logger = setup_logger(__name__)


class CosyVoiceServer:
    """重构后的CosyVoice WebSocket服务器"""
    
    def __init__(self, model_dir: str, config: ServerConfig):
        self.model_dir = model_dir
        self.config = config
        
        # 初始化组件
        self.connection_manager = ConnectionManager(config)
        
        # 初始化模型
        self._init_model()
        
        # 初始化处理器
        self._init_handlers()
    
    def _init_model(self):
        """初始化CosyVoice模型"""
        try:
            self.cosyvoice = CosyVoice(self.model_dir)
            logger.info(f"✅ CosyVoice model loaded from {self.model_dir}")
        except Exception:
            try:
                self.cosyvoice = CosyVoice2(self.model_dir)
                logger.info(f"✅ CosyVoice2 model loaded from {self.model_dir}")
            except Exception as e:
                logger.error(f"❌ Failed to load model: {e}")
                raise TypeError('No valid model type found!')
    
    def _init_handlers(self):
        """初始化处理器"""
        # 准备电话模式配置
        telephony_config = {
            'enabled': self.config.telephony_mode,
            'codec': self.config.telephony_codec,
            'sample_rate': self.config.telephony_sample_rate,
            'use_native_rate': getattr(self.config, 'use_native_telephony', True)
        }
        
        self.handlers = {
            'zero_shot': ZeroShotHandler(self.cosyvoice, self.config.synthesis_timeout, telephony_config),
            'sft': SFTHandler(self.cosyvoice, self.config.synthesis_timeout, telephony_config),
            'cross_lingual': CrossLingualHandler(self.cosyvoice, self.config.synthesis_timeout, telephony_config),
            'instruct': InstructHandler(self.cosyvoice, self.config.synthesis_timeout, telephony_config),
        }
        
        # 获取模型的实际采样率
        model_sample_rate = getattr(self.cosyvoice, 'sample_rate', 24000)
        mode_desc = f"电话模式 ({self.config.telephony_sample_rate}Hz {self.config.telephony_codec.upper()})" if self.config.telephony_mode else f"标准模式 ({model_sample_rate}Hz PCM)"
        logger.info(f"✅ 处理器初始化完成: {list(self.handlers.keys())} - {mode_desc}")
        logger.info(f"📊 模型原生采样率: {model_sample_rate}Hz")
    
    async def handle_client(self, websocket: websockets.WebSocketServerProtocol, path: str):
        """处理客户端连接"""
        connection_id = await self.connection_manager.register_connection(websocket)
        if connection_id is None:
            return
        
        try:
            # 如果是活跃连接，发送欢迎消息
            if connection_id in self.connection_manager.active_connections:
                await self._send_welcome_message(websocket, connection_id)
            
            # 处理消息
            async for message in websocket:
                try:
                    # 检查连接状态
                    if connection_id not in self.connection_manager.active_connections:
                        # 如果不在活跃连接中，可能在队列中等待
                        continue
                    
                    # 解析消息
                    request_data = json.loads(message)
                    request_type = request_data.get('type', '')
                    session_id = request_data.get('session_id', '')
                    
                    logger.info(f"📨 收到请求 [{connection_id[:8]}]: {request_type}")
                    
                    # 分发到对应的处理器
                    if request_type in self.handlers:
                        await self.handlers[request_type].process_request(
                            websocket, request_data, session_id, connection_id,
                            self.connection_manager.active_connections,
                            self.connection_manager.update_activity
                        )
                    else:
                        await self._send_error(websocket, f"不支持的请求类型: {request_type}", "UNSUPPORTED_TYPE")
                
                except json.JSONDecodeError:
                    await self._send_error(websocket, "无效的JSON格式", "INVALID_JSON")
                except Exception as e:
                    logger.error(f"❌ 消息处理错误 [{connection_id[:8]}]: {e}")
                    await self._send_error(websocket, str(e), "MESSAGE_ERROR")
        
        except websockets.exceptions.ConnectionClosed:
            logger.info(f"🔌 客户端连接关闭: {connection_id[:8]}")
        except Exception as e:
            logger.error(f"❌ 连接处理错误 [{connection_id[:8]}]: {e}")
        finally:
            await self.connection_manager.unregister_connection(connection_id)
    
    async def _send_welcome_message(self, websocket: websockets.WebSocketServerProtocol, connection_id: str):
        """发送欢迎消息"""
        # 获取可用说话人列表
        available_speakers = []
        try:
            if hasattr(self.cosyvoice, 'list_available_spks'):
                available_speakers = self.cosyvoice.list_available_spks()
            else:
                available_speakers = ["中文女", "中文男", "英文女", "英文男"]
        except Exception as e:
            logger.error(f"❌ 获取说话人列表失败: {e}")
            available_speakers = ["中文女", "中文男", "英文女", "英文男"]
        
        welcome_msg = {
            "type": "connection_established",
            "connection_id": connection_id,
            "supported_modes": list(self.handlers.keys()),
            "available_speakers": available_speakers,
            "queue_wait_time": 0.0,
            "message": "连接建立成功",
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(welcome_msg))
        except Exception:
            pass
    
    async def _send_error(self, websocket: websockets.WebSocketServerProtocol, 
                         message: str, error_code: str = "GENERAL_ERROR"):
        """发送错误消息"""
        import time
        error_response = {
            "type": "error",
            "error_code": error_code,
            "message": message,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(error_response))
        except Exception:
            pass
    
    async def start_server(self, host: str = "0.0.0.0", port: int = 8765):
        """启动服务器"""
        logger.info(f"🚀 启动重构版CosyVoice WebSocket服务器 {host}:{port}")
        logger.info(f"📊 配置: 最大连接={self.config.max_connections}, 最大队列={self.config.max_queue_size}")
        logger.info(f"⏰ 超时设置: 队列={self.config.queue_timeout}s, 连接={self.config.connection_timeout}s")
        logger.info(f"🎯 支持模式: {list(self.handlers.keys())}")
        
        # 启动后台管理任务
        await self.connection_manager.start_background_tasks()
        
        server = await websockets.serve(
            self.handle_client,
            host,
            port,
            max_size=50 * 1024 * 1024,  # 50MB max message size
            ping_interval=60,           # 60秒发送一次ping
            ping_timeout=30,            # 30秒ping超时
            close_timeout=10            # 10秒关闭超时
        )
        
        logger.info(f"✅ 重构版服务器运行在 ws://{host}:{port}")
        return server
    
    async def shutdown(self):
        """优雅关闭服务器"""
        logger.info("🔄 开始优雅关闭服务器...")
        
        # 清理音频转换器
        if hasattr(self, 'handlers') and self.handlers:
            for handler_name, handler in self.handlers.items():
                try:
                    handler.cleanup_telephony_converter()
                except Exception as e:
                    logger.error(f"❌ 清理{handler_name}处理器失败: {e}")
        
        # 停止后台任务
        await self.connection_manager.stop_background_tasks()
        
        # 通知并关闭所有连接
        await self._notify_shutdown()
        
        # 打印最终统计
        stats = self.connection_manager.stats
        logger.info(f"📊 服务器统计: 总连接={stats.total_connections}, 总请求={stats.total_requests}")
        logger.info(f"📊 拒绝统计: 队列满={stats.queue_rejections}, 超时断开={stats.timeout_disconnections}")
        logger.info(f"📊 运行时长: {stats.get_uptime():.1f}秒")
        logger.info("✅ 服务器已优雅关闭")
    
    async def _notify_shutdown(self):
        """通知所有连接服务器关闭"""
        import time
        shutdown_msg = {
            "type": "server_shutdown",
            "message": "服务器正在关闭，请保存您的工作",
            "timestamp": time.time()
        }
        
        # 关闭活跃连接
        for conn_id, stats in list(self.connection_manager.active_connections.items()):
            try:
                await stats.websocket.send(json.dumps(shutdown_msg))
                await stats.websocket.close(code=1000, reason="Server shutdown")
            except Exception:
                pass
        
        # 关闭队列中的连接
        for conn_id, queued_conn in list(self.connection_manager.queued_connections.items()):
            try:
                await queued_conn.websocket.send(json.dumps(shutdown_msg))
                await queued_conn.websocket.close(code=1000, reason="Server shutdown")
            except Exception:
                pass


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


async def main():
    """主函数"""
    parser = argparse.ArgumentParser(description='重构版CosyVoice WebSocket服务器')
    parser.add_argument('--host', type=str, default=os.environ.get('COSYVOICE_WS_HOST', '0.0.0.0'),
                       help='服务器地址')
    parser.add_argument('--port', type=int, default=_env_int('COSYVOICE_WS_PORT', 8765),
                       help='服务器端口')
    parser.add_argument('--model_dir', type=str,
                       default=os.environ.get('COSYVOICE_WS_MODEL_DIR', 'pretrained_models/CosyVoice2-0.5B'),
                       help='模型目录路径')
    parser.add_argument('--max_connections', type=int,
                       default=_env_int('COSYVOICE_WS_MAX_CONNECTIONS', 10),
                       help='最大并发活跃连接数')
    parser.add_argument('--max_queue_size', type=int,
                       default=_env_int('COSYVOICE_WS_MAX_QUEUE_SIZE', 20),
                       help='最大队列大小')
    
    # 电话系统兼容性参数
    parser.add_argument('--telephony-mode', action='store_true',
                       default=_env_bool('COSYVOICE_WS_TELEPHONY_MODE', False),
                       help='启用电话系统兼容模式 (8kHz μ-law输出)')
    parser.add_argument('--telephony-codec', choices=['ulaw', 'alaw'],
                       default=os.environ.get('COSYVOICE_WS_TELEPHONY_CODEC', 'ulaw'),
                       help='电话编码格式 (默认: ulaw)')
    parser.add_argument('--telephony-sample-rate', type=int,
                       default=_env_int('COSYVOICE_WS_TELEPHONY_SAMPLE_RATE', 8000),
                       help='电话模式采样率 (默认: 8000Hz)')
    parser.add_argument('--use-native-telephony', action='store_true',
                       default=_env_bool('COSYVOICE_WS_USE_NATIVE_TELEPHONY', True),
                       help='使用优化的原生电话模式，避免转换损耗')
    parser.add_argument('--disable-native-telephony', action='store_false',
                       dest='use_native_telephony',
                       help='禁用优化的原生电话模式')
    
    args = parser.parse_args()
    
    # 处理模型路径
    if args.model_dir and not os.path.isabs(args.model_dir):
        args.model_dir = os.path.join(COSYVOICE_ROOT, args.model_dir)
        args.model_dir = os.path.normpath(args.model_dir)
    
    logger.info(f"📁 使用模型目录: {args.model_dir}")
    
    # 电话模式信息
    if args.telephony_mode:
        logger.info(f"📞 电话模式已启用: {args.telephony_codec.upper()} @ {args.telephony_sample_rate}Hz")
        logger.info("使用Python内置audioop库进行直接音频转换")
        logger.info("✅ 无需FFmpeg依赖，转换性能更优")
    else:
        logger.info("🎵 标准模式 (24kHz PCM)")
    
    # 创建服务器配置
    config = ServerConfig(
        model_dir=args.model_dir,
        max_connections=args.max_connections,
        max_queue_size=args.max_queue_size,
        host=args.host,
        port=args.port,
        telephony_mode=args.telephony_mode,
        telephony_codec=args.telephony_codec,
        telephony_sample_rate=args.telephony_sample_rate,
        use_native_telephony=getattr(args, 'use_native_telephony', True)
    )
    
    # 创建并启动服务器
    server_instance = CosyVoiceServer(args.model_dir, config)
    server = await server_instance.start_server(args.host, args.port)
    
    # 保持服务器运行
    try:
        await server.wait_closed()
    except KeyboardInterrupt:
        logger.info("🛑 收到中断信号，开始关闭服务器...")
        await server_instance.shutdown()
        server.close()
        await server.wait_closed()
        logger.info("✅ 服务器已完全关闭")


if __name__ == "__main__":
    import time
    asyncio.run(main())
