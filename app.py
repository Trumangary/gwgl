# -*- coding: utf-8 -*-
from flask import Flask, redirect, url_for, request, abort
import ipaddress
import os
import secrets
from config import UPLOAD_FOLDER, ALLOWED_IPS, USE_PROXY_FIX, PROXY_FIX_IPS, get_allowed_ips

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_secret_key():
    """从 secret.key 读取会话密钥；首次启动自动生成并设为仅属主可读"""
    key_path = os.path.join(BASE_DIR, 'secret.key')
    if not os.path.exists(key_path):
        with open(key_path, 'w') as f:
            f.write(secrets.token_hex(32))
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    with open(key_path) as f:
        return f.read().strip() or secrets.token_hex(32)


def create_app():
    app = Flask(__name__)
    app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
    app.config['SECRET_KEY'] = load_secret_key()
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)

    # ===== IP 白名单中间件（白名单存数据库，可在系统管理页增删）=====
    def is_ip_allowed(ip):
        for allowed in get_allowed_ips():
            try:
                # 支持 CIDR 网段（如 '192.168.1.0/24'）
                if ipaddress.ip_address(ip) in ipaddress.ip_network(allowed, strict=False):
                    return True
            except ValueError:
                if ip == allowed:
                    return True
        return False

    @app.before_request
    def limit_remote_ip():
        # 获取真实客户端 IP（考虑反向代理）
        forwarded = request.headers.get('X-Forwarded-For')
        if forwarded:
            client_ip = forwarded.split(',')[0].strip()
        else:
            client_ip = request.remote_addr

        if not is_ip_allowed(client_ip):
            abort(403, description=f"您的 IP ({client_ip}) 不在允许访问列表中。如有疑问，请联系管理员。")

    # ===== 如果使用反向代理，启用 ProxyFix =====
    if USE_PROXY_FIX:
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_port=1)

    # ===== 注册蓝图 =====
    from routes.gongwen import gongwen_bp
    from routes.manage import manage_bp
    from routes.other import other_bp
    from routes.logs import logs_bp
    from routes.meeting import meeting_bp
    from routes.lingdao import lingdao_bp
    from routes.dashboard import dashboard_bp
    from routes.audit import audit_bp
    from routes.weekly import weekly_bp
    from routes.keshi import keshi_bp

    app.register_blueprint(gongwen_bp)
    app.register_blueprint(manage_bp)
    app.register_blueprint(other_bp)
    app.register_blueprint(logs_bp)
    app.register_blueprint(meeting_bp)
    app.register_blueprint(lingdao_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(audit_bp)
    app.register_blueprint(weekly_bp)
    app.register_blueprint(keshi_bp)

    # 导航角标已按用户要求移除（2026-11-18）：不再注入 keshi_badge，
    # 待办数仍可经 utils.keshi.badge_count() / dashboard_lists() 在首页面板查询。

    @app.route('/')
    def root():
        return redirect(url_for('dashboard.index'))

    return app