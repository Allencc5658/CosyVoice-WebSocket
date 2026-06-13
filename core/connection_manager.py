import asyncio
import json
import time
import uuid
from typing import Dict, Optional

import websockets

from core.models import QueuedConnection, ConnectionStats, ServerConfig, ServerStats
from utils.logger import get_logger

logger = get_logger(__name__)


class ConnectionManager:
    """连接管理器"""
    
    def __init__(self, config: ServerConfig):
        self.config = config
        self.stats = ServerStats()
        self.stats.start_time = time.time()
        
        # 连接管理
        self.active_connections: Dict[str, ConnectionStats] = {}
        self.connection_queue: asyncio.Queue = asyncio.Queue(maxsize=config.max_queue_size)
        self.queued_connections: Dict[str, QueuedConnection] = {}
        
        # 运行状态
        self.is_running = False
        self.cleanup_task: Optional[asyncio.Task] = None
        self.heartbeat_task: Optional[asyncio.Task] = None
    
    async def register_connection(self, websocket: websockets.WebSocketServerProtocol) -> Optional[str]:
        """注册新连接"""
        connection_id = str(uuid.uuid4())
        current_time = time.time()
        
        # 如果有活跃连接位置，直接分配
        if len(self.active_connections) < self.config.max_connections:
            stats = ConnectionStats(
                connection_id=connection_id,
                websocket=websocket,
                connect_time=current_time,
                last_activity=current_time
            )
            self.active_connections[connection_id] = stats
            self.stats.total_connections += 1
            
            logger.info(f"✅ 连接 {connection_id[:8]} 直接分配活跃位置 ({len(self.active_connections)}/{self.config.max_connections})")
            return connection_id
        
        # 检查队列是否已满
        if self.connection_queue.full():
            self.stats.queue_rejections += 1
            logger.warning(f"❌ 队列已满，拒绝连接 {connection_id[:8]} (队列大小: {self.config.max_queue_size})")
            await self._send_queue_full_error(websocket)
            return None
        
        # 加入等待队列
        queue_position = self.connection_queue.qsize() + 1
        queued_conn = QueuedConnection(
            websocket=websocket,
            connection_id=connection_id,
            queue_time=current_time,
            queue_position=queue_position
        )
        
        self.queued_connections[connection_id] = queued_conn
        await self.connection_queue.put(queued_conn)
        
        logger.info(f"🔄 连接 {connection_id[:8]} 加入队列 (位置: {queue_position})")
        await self._send_queue_status(websocket, connection_id, queue_position)
        
        return connection_id
    
    async def unregister_connection(self, connection_id: str):
        """注销连接"""
        if connection_id in self.active_connections:
            del self.active_connections[connection_id]
            logger.info(f"🔌 活跃连接注销: {connection_id[:8]} ({len(self.active_connections)}/{self.config.max_connections})")
            
            # 尝试从队列提升下一个连接
            await self.promote_from_queue()
        
        elif connection_id in self.queued_connections:
            del self.queued_connections[connection_id]
            logger.info(f"🔌 队列连接注销: {connection_id[:8]}")
    
    async def update_activity(self, connection_id: str):
        """更新连接活跃时间"""
        if connection_id in self.active_connections:
            self.active_connections[connection_id].last_activity = time.time()
            self.active_connections[connection_id].request_count += 1
            self.stats.total_requests += 1
    
    async def promote_from_queue(self) -> Optional[str]:
        """从队列中提升连接到活跃状态"""
        if len(self.active_connections) >= self.config.max_connections:
            return None
        
        try:
            # 从队列中取出下一个连接
            queued_conn: QueuedConnection = await asyncio.wait_for(
                self.connection_queue.get(), timeout=0.1
            )
            
            connection_id = queued_conn.connection_id
            
            # 检查连接是否还在等待
            if connection_id not in self.queued_connections:
                return None
            
            # 检查队列超时
            wait_time = time.time() - queued_conn.queue_time
            if wait_time > self.config.queue_timeout:
                logger.warning(f"⏰ 连接 {connection_id[:8]} 队列超时 ({wait_time:.1f}s)")
                await self._handle_queue_timeout(queued_conn)
                return None
            
            # 提升到活跃连接
            stats = ConnectionStats(
                connection_id=connection_id,
                websocket=queued_conn.websocket,
                connect_time=time.time(),
                last_activity=time.time()
            )
            
            self.active_connections[connection_id] = stats
            del self.queued_connections[connection_id]
            self.stats.total_connections += 1
            
            # 发送连接建立通知
            await self._send_connection_established(queued_conn.websocket, connection_id, wait_time)
            
            logger.info(f"⬆️ 连接 {connection_id[:8]} 从队列提升到活跃 (等待: {wait_time:.1f}s)")
            return connection_id
            
        except asyncio.TimeoutError:
            return None
        except Exception as e:
            logger.error(f"队列提升错误: {e}")
            return None
    
    async def start_background_tasks(self):
        """启动后台管理任务"""
        if self.is_running:
            return
        
        self.is_running = True
        self.cleanup_task = asyncio.create_task(self._periodic_cleanup())
        self.heartbeat_task = asyncio.create_task(self._heartbeat_monitor())
        logger.info("🔄 后台管理任务已启动")
    
    async def stop_background_tasks(self):
        """停止后台任务"""
        self.is_running = False
        
        if self.cleanup_task:
            self.cleanup_task.cancel()
            try:
                await self.cleanup_task
            except asyncio.CancelledError:
                pass
        
        if self.heartbeat_task:
            self.heartbeat_task.cancel()
            try:
                await self.heartbeat_task
            except asyncio.CancelledError:
                pass
        
        logger.info("🔄 后台管理任务已停止")
    
    async def _periodic_cleanup(self):
        """定期清理超时连接"""
        while self.is_running:
            try:
                current_time = time.time()
                timeout_connections = []
                
                # 检查活跃连接超时
                for conn_id, stats in self.active_connections.items():
                    idle_time = current_time - stats.last_activity
                    if idle_time > self.config.connection_timeout:
                        timeout_connections.append(conn_id)
                
                # 清理超时的活跃连接
                for conn_id in timeout_connections:
                    logger.warning(f"⏰ 清理超时活跃连接: {conn_id[:8]}")
                    await self._handle_connection_timeout(conn_id)
                
                # 检查队列连接超时
                timeout_queued = []
                for conn_id, queued_conn in self.queued_connections.items():
                    wait_time = current_time - queued_conn.queue_time
                    if wait_time > self.config.queue_timeout:
                        timeout_queued.append(queued_conn)
                
                # 清理超时的队列连接
                for queued_conn in timeout_queued:
                    await self._handle_queue_timeout(queued_conn)
                
                await asyncio.sleep(10)  # 每10秒检查一次
                
            except Exception as e:
                logger.error(f"定期清理错误: {e}")
                await asyncio.sleep(10)
    
    async def _heartbeat_monitor(self):
        """心跳监控"""
        while self.is_running:
            try:
                current_time = time.time()
                
                # 发送统计信息日志
                if len(self.active_connections) > 0 or len(self.queued_connections) > 0:
                    logger.info(f"💓 心跳检查 - 活跃: {len(self.active_connections)}/{self.config.max_connections}, "
                              f"队列: {len(self.queued_connections)}/{self.config.max_queue_size}, "
                              f"总连接: {self.stats.total_connections}, 总请求: {self.stats.total_requests}")
                
                # 向活跃连接发送心跳
                for conn_id, stats in list(self.active_connections.items()):
                    try:
                        heartbeat_msg = {
                            "type": "heartbeat",
                            "connection_id": conn_id,
                            "server_time": current_time,
                            "connection_duration": current_time - stats.connect_time,
                            "request_count": stats.request_count
                        }
                        await stats.websocket.send(json.dumps(heartbeat_msg))
                    except Exception:
                        # 连接已断开，标记为清理
                        logger.warning(f"💔 心跳失败，连接断开: {conn_id[:8]}")
                        await self.unregister_connection(conn_id)
                
                await asyncio.sleep(self.config.heartbeat_interval)
                
            except Exception as e:
                logger.error(f"心跳监控错误: {e}")
                await asyncio.sleep(self.config.heartbeat_interval)
    
    async def _send_queue_full_error(self, websocket: websockets.WebSocketServerProtocol):
        """发送队列已满错误"""
        error_msg = {
            "type": "error",
            "error_code": "QUEUE_FULL",
            "message": f"服务器繁忙，队列已满 (最大队列: {self.config.max_queue_size})",
            "retry_after": 60,
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(error_msg))
            await websocket.close(code=1013, reason="Queue full")
        except Exception:
            pass
    
    async def _send_queue_status(self, websocket: websockets.WebSocketServerProtocol, connection_id: str, position: int):
        """发送队列状态"""
        estimated_wait = position * 30
        status_msg = {
            "type": "queue_status",
            "connection_id": connection_id,
            "queue_position": position,
            "estimated_wait_seconds": estimated_wait,
            "message": f"正在队列中等待，位置: {position}，预计等待: {estimated_wait}秒",
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(status_msg))
        except Exception:
            pass
    
    async def _send_connection_established(self, websocket: websockets.WebSocketServerProtocol, connection_id: str, wait_time: float):
        """发送连接建立通知"""
        welcome_msg = {
            "type": "connection_established",
            "connection_id": connection_id,
            "supported_modes": ["sft", "zero_shot", "cross_lingual", "instruct"],
            "queue_wait_time": wait_time,
            "message": f"连接建立成功，队列等待时间: {wait_time:.1f}秒",
            "timestamp": time.time()
        }
        try:
            await websocket.send(json.dumps(welcome_msg))
        except Exception:
            pass
    
    async def _handle_connection_timeout(self, connection_id: str):
        """处理连接超时"""
        if connection_id in self.active_connections:
            stats = self.active_connections[connection_id]
            timeout_msg = {
                "type": "error",
                "error_code": "CONNECTION_TIMEOUT",
                "message": f"连接空闲超时 ({self.config.connection_timeout}秒)，连接将被关闭",
                "timestamp": time.time()
            }
            try:
                await stats.websocket.send(json.dumps(timeout_msg))
                await stats.websocket.close(code=1000, reason="Connection timeout")
            except Exception:
                pass
            finally:
                await self.unregister_connection(connection_id)
                self.stats.timeout_disconnections += 1
    
    async def _handle_queue_timeout(self, queued_conn: QueuedConnection):
        """处理队列超时"""
        connection_id = queued_conn.connection_id
        if connection_id in self.queued_connections:
            del self.queued_connections[connection_id]
            self.stats.timeout_disconnections += 1
            
            timeout_msg = {
                "type": "error",
                "error_code": "QUEUE_TIMEOUT",
                "message": f"队列等待超时 ({self.config.queue_timeout}秒)，连接将被关闭",
                "timestamp": time.time()
            }
            try:
                await queued_conn.websocket.send(json.dumps(timeout_msg))
                await queued_conn.websocket.close(code=1000, reason="Queue timeout")
            except Exception:
                pass
