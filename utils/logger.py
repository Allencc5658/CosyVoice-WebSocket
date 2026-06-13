import logging
from datetime import datetime


class ChinaTimeFormatter(logging.Formatter):
    """中国时区日志格式化器"""
    def formatTime(self, record, datefmt=None):
        dt = datetime.fromtimestamp(record.created)
        if datefmt:
            s = dt.strftime(datefmt)
        else:
            s = dt.strftime('%Y-%m-%d %H:%M:%S')
        return s


def setup_logger(name: str = __name__, level: int = logging.INFO) -> logging.Logger:
    """设置日志记录器"""
    # 创建格式化器
    formatter = ChinaTimeFormatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s')
    
    # 创建处理器
    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    
    # 配置根日志记录器
    logging.root.handlers.clear()
    logging.root.addHandler(handler)
    logging.basicConfig(level=level, handlers=[])
    
    # 创建并返回指定名称的日志记录器
    logger = logging.getLogger(name)
    return logger


def get_logger(name: str) -> logging.Logger:
    """获取日志记录器"""
    return logging.getLogger(name)
