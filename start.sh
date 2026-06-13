#!/bin/bash
# Linux/macOS 部署脚本
# CosyVoice WebSocket TTS 服务器

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="${COSYVOICE_ROOT:-$(cd "$SCRIPT_DIR/../../.." && pwd)}"
WEBSOCKET_DIR="$SCRIPT_DIR"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8765}"
MODEL_DIR="${MODEL_DIR:-$PROJECT_DIR/pretrained_models/CosyVoice2-0.5B}"
MAX_CONNECTIONS="${MAX_CONNECTIONS:-10}"

cd "$PROJECT_DIR"

echo "🚀 CosyVoice Linux 部署脚本"
echo "=================================="

# 颜色定义
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# 日志函数
log_info() {
    echo -e "${BLUE}[INFO]${NC} $1"
}

log_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

log_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

log_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# 检查系统要求
check_requirements() {
    log_info "检查系统要求..."
    
    # 检查 Python
    if ! command -v python3 &> /dev/null; then
        log_error "Python3 未安装"
        exit 1
    fi
    
    python_version=$(python3 --version | cut -d' ' -f2)
    log_success "Python版本: $python_version"
    
    # 检查 pip
    if ! command -v pip3 &> /dev/null; then
        log_error "pip3 未安装"
        exit 1
    fi
    
    # 检查 CUDA (可选)
    if command -v nvidia-smi &> /dev/null; then
        log_success "检测到 NVIDIA GPU"
        nvidia-smi --query-gpu=name --format=csv,noheader,nounits
    else
        log_warning "未检测到 NVIDIA GPU，将使用 CPU 模式"
    fi
}

# 安装依赖
install_dependencies() {
    log_info "安装 Python 依赖..."
    
    # 创建虚拟环境（推荐）
    if [ ! -d "venv" ]; then
        log_info "创建虚拟环境..."
        python3 -m venv venv
    fi
    
    # 激活虚拟环境
    source venv/bin/activate
    
    # 升级 pip
    pip install --upgrade pip
    
    # 安装 WebSocket 扩展依赖
    requirements_file="$WEBSOCKET_DIR/requirements.txt"
    if [ -f "$requirements_file" ]; then
        pip install -r "$requirements_file"
    else
        log_error "requirements.txt 文件不存在: $requirements_file"
        exit 1
    fi
    
    log_success "依赖安装完成"
}

# 修复 weight_norm 警告
fix_weight_norm() {
    log_info "修复 weight_norm 弃用警告..."
    
    if [ -f "fix_weight_norm.py" ]; then
        python3 fix_weight_norm.py
        log_success "weight_norm 修复完成"
    else
        log_warning "fix_weight_norm.py 不存在，跳过修复"
    fi
}

# 下载模型（如果需要）
download_models() {
    log_info "检查模型文件..."
    
    model_dir="$PROJECT_DIR/pretrained_models"
    if [ ! -d "$model_dir" ]; then
        log_warning "模型目录不存在，请手动下载模型到 $model_dir"
        return
    fi
    
    # 检查模型文件
    if [ -z "$(ls -A $model_dir)" ]; then
        log_warning "模型目录为空，请下载 CosyVoice 模型"
        log_info "下载地址: https://github.com/FunAudioLLM/CosyVoice"
    else
        log_success "模型文件已存在"
    fi
}

# 配置防火墙
configure_firewall() {
    log_info "配置防火墙端口..."
    
    # Ubuntu/Debian
    if command -v ufw &> /dev/null; then
        sudo ufw allow 8765/tcp
        log_success "UFW 防火墙规则已添加 (端口 8765)"
    fi
    
    # CentOS/RHEL
    if command -v firewall-cmd &> /dev/null; then
        sudo firewall-cmd --permanent --add-port=8765/tcp
        sudo firewall-cmd --reload
        log_success "firewalld 防火墙规则已添加 (端口 8765)"
    fi
}

# 创建系统服务
create_systemd_service() {
    log_info "创建 systemd 服务..."
    
    current_dir="$PROJECT_DIR"
    user_name=$(whoami)
    
    cat > cosyvoice.service << EOF
[Unit]
Description=CosyVoice WebSocket TTS Service
After=network.target

[Service]
Type=simple
User=$user_name
WorkingDirectory=$current_dir
Environment=COSYVOICE_ROOT=$PROJECT_DIR
Environment=PATH=$current_dir/venv/bin
ExecStart=$current_dir/venv/bin/python $WEBSOCKET_DIR/server.py --host $HOST --port $PORT --model_dir $MODEL_DIR --max_connections $MAX_CONNECTIONS
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

    sudo mv cosyvoice.service /etc/systemd/system/
    sudo systemctl daemon-reload
    
    log_success "systemd 服务已创建"
    log_info "启用服务: sudo systemctl enable cosyvoice"
    log_info "启动服务: sudo systemctl start cosyvoice"
    log_info "查看状态: sudo systemctl status cosyvoice"
}

# 启动服务
start_service() {
    log_info "启动 CosyVoice 服务..."
    
    # 激活虚拟环境
    if [ -d "venv" ]; then
        source venv/bin/activate
    fi
    
    # 检查服务器文件
    server_script="$WEBSOCKET_DIR/server.py"
    if [ ! -f "$server_script" ]; then
        log_error "服务器文件不存在: $server_script"
        exit 1
    fi
    
    # 启动服务器
    log_success "CosyVoice WebSocket 服务器启动中..."
    log_info "CosyVoice 根目录: $PROJECT_DIR"
    log_info "模型目录: $MODEL_DIR"
    log_info "服务地址: ws://localhost:$PORT"
    log_info "局域网访问: ws://$(hostname -I | cut -d' ' -f1):$PORT"
    log_info "按 Ctrl+C 停止服务"
    
    COSYVOICE_ROOT="$PROJECT_DIR" python3 "$server_script" \
        --host "$HOST" \
        --port "$PORT" \
        --model_dir "$MODEL_DIR" \
        --max_connections "$MAX_CONNECTIONS"
}

# 显示帮助
show_help() {
    echo "使用方法: $0 [选项]"
    echo ""
    echo "选项:"
    echo "  install     - 安装依赖和配置环境"
    echo "  start       - 启动 WebSocket 服务器"
    echo "  service     - 创建 systemd 服务"
    echo "  firewall    - 配置防火墙"
    echo "  fix         - 修复 weight_norm 警告"
    echo "  help        - 显示此帮助信息"
    echo ""
    echo "示例:"
    echo "  $0 install  # 完整安装"
    echo "  $0 start    # 启动服务"
    echo ""
    echo "环境变量:"
    echo "  COSYVOICE_ROOT   CosyVoice 项目根目录，默认按脚本位置向上三级推断"
    echo "  HOST             监听地址，默认 0.0.0.0"
    echo "  PORT             监听端口，默认 8765"
    echo "  MODEL_DIR        模型目录，默认 \$COSYVOICE_ROOT/pretrained_models/CosyVoice2-0.5B"
    echo "  MAX_CONNECTIONS  最大连接数，默认 10"
}

# 主函数
main() {
    case "${1:-start}" in
        "install")
            check_requirements
            install_dependencies
            fix_weight_norm
            download_models
            log_success "安装完成！使用 '$0 start' 启动服务"
            ;;
        "start")
            start_service
            ;;
        "service")
            create_systemd_service
            ;;
        "firewall")
            configure_firewall
            ;;
        "fix")
            fix_weight_norm
            ;;
        "help"|"-h"|"--help")
            show_help
            ;;
        *)
            log_error "未知选项: $1"
            show_help
            exit 1
            ;;
    esac
}

# 运行主函数
main "$@"
