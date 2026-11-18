# -*- coding: utf-8 -*-
from flask import Blueprint, request, render_template, redirect, url_for
import sqlite3
import ipaddress
from config import DB_PATH, ALLOWED_IPS, get_allowed_ips
from utils.helpers import get_units, get_departments, split_batch_input
from utils.logger import log_operation

manage_bp = Blueprint('manage', __name__, url_prefix='/manage')

WHITELIST_CREATE_SQL = """CREATE TABLE IF NOT EXISTS ip_whitelist (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ip TEXT UNIQUE NOT NULL,
    remark TEXT DEFAULT '',
    created_at TEXT DEFAULT (datetime('now','localtime'))
)"""


def get_whitelist_entries():
    """读取白名单明细；表为空时用静态 ALLOWED_IPS 初始化"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    c.execute(WHITELIST_CREATE_SQL)
    c.execute("SELECT COUNT(*) FROM ip_whitelist")
    if c.fetchone()[0] == 0:
        c.executemany("INSERT OR IGNORE INTO ip_whitelist (ip, remark) VALUES (?, ?)",
                      [(ip, '初始白名单') for ip in ALLOWED_IPS])
        conn.commit()
    rows = c.execute("SELECT * FROM ip_whitelist ORDER BY id").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _norm_ip(text):
    """校验并规范化 IP 或 CIDR 网段，非法返回 None"""
    text = text.strip()
    if not text:
        return None
    try:
        if '/' in text:
            return str(ipaddress.ip_network(text, strict=False))
        return str(ipaddress.ip_address(text))
    except ValueError:
        return None


@manage_bp.route('/units')
def manage_units():
    units = get_units()
    return render_template('manage_units.html', units=units, msg=None)


@manage_bp.route('/add_unit', methods=['POST'])
def add_unit():
    name = request.form.get('unit_name', '').strip()
    msg = None
    if name:
        items = split_batch_input(name)
        added = 0
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            for item in items:
                try:
                    c.execute('INSERT OR IGNORE INTO laiwen_jiguan (name) VALUES (?)', (item,))
                    if c.rowcount > 0:
                        added += 1
                except:
                    pass
            conn.commit()
            conn.close()
            msg = f'✅ 成功添加 {added} 个来文机关'
            if added > 0:
                log_operation('导入', 0, f'批量添加来文机关 {added} 个', '', request.remote_addr)
        except:
            pass
    units = get_units()
    return render_template('manage_units.html', units=units, msg=msg)


@manage_bp.route('/delete_unit/<name>')
def delete_unit(name):
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM laiwen_jiguan WHERE name=?", (name,))
        conn.commit()
        conn.close()
        log_operation('删除', 0, f'删除来文机关: {name}', '', request.remote_addr)
    except:
        pass
    return redirect(url_for('manage.manage_units'))


@manage_bp.route('/departments')
def manage_departments():
    departments = get_departments()
    return render_template('manage_departments.html', departments=departments, msg=None)


@manage_bp.route('/add_department', methods=['POST'])
def add_department():
    name = request.form.get('dept_name', '').strip()
    msg = None
    if name:
        items = split_batch_input(name)
        added = 0
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            for item in items:
                try:
                    c.execute('INSERT OR IGNORE INTO zeren_bumen (name) VALUES (?)', (item,))
                    if c.rowcount > 0:
                        added += 1
                except:
                    pass
            conn.commit()
            conn.close()
            msg = f'✅ 成功添加 {added} 个责任部门'
            if added > 0:
                log_operation('导入', 0, f'批量添加责任部门 {added} 个', '', request.remote_addr)
        except:
            pass
    departments = get_departments()
    return render_template('manage_departments.html', departments=departments, msg=msg)


@manage_bp.route('/delete_department/<name>')
def delete_department(name):
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("DELETE FROM zeren_bumen WHERE name=?", (name,))
        conn.commit()
        conn.close()
        log_operation('删除', 0, f'删除责任部门: {name}', '', request.remote_addr)
    except:
        pass
    return redirect(url_for('manage.manage_departments'))


# ===== IP 白名单管理 =====

@manage_bp.route('/whitelist')
def manage_whitelist():
    entries = get_whitelist_entries()
    return render_template('manage_whitelist.html', entries=entries, msg=None, msg_type='success', my_ip=request.remote_addr or '')


@manage_bp.route('/whitelist/add', methods=['POST'])
def whitelist_add():
    raw = request.form.get('ip', '').strip()
    remark = request.form.get('remark', '').strip()
    msg, msg_type = None, 'success'

    if raw:
        items = [x.strip() for x in raw.replace('；', ';').split(';') if x.strip()]
        added, bad = 0, []
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute(WHITELIST_CREATE_SQL)
            for item in items:
                normalized = _norm_ip(item)
                if not normalized:
                    bad.append(item)
                    continue
                c.execute("INSERT OR IGNORE INTO ip_whitelist (ip, remark) VALUES (?, ?)",
                          (normalized, remark))
                if c.rowcount > 0:
                    added += 1
            conn.commit()
            conn.close()
            if added:
                log_operation('导入', 0, f'白名单新增 {added} 个IP',
                              ('非法跳过: ' + '、'.join(bad)) if bad else '', request.remote_addr)
            if bad:
                msg = f'⚠️ 成功添加 {added} 个；以下格式无效未添加：{"、".join(bad)}'
                msg_type = 'warning' if added else 'error'
            elif added:
                msg = f'✅ 成功添加 {added} 个IP/网段'
            else:
                msg = 'ℹ️ 所填IP已存在，未重复添加'
        except Exception as e:
            msg = f'❌ 操作失败：{e}'
            msg_type = 'error'
    else:
        msg = '⚠️ 请填写要添加的IP或网段'
        msg_type = 'error'

    entries = get_whitelist_entries()
    return render_template('manage_whitelist.html', entries=entries, msg=msg, msg_type=msg_type, my_ip=request.remote_addr or '')


@manage_bp.route('/whitelist/remark/<int:entry_id>', methods=['POST'])
def whitelist_remark(entry_id):
    """修改白名单条目的备注（如对应人名、部门）"""
    remark = (request.form.get('remark') or '').strip()
    entries = get_whitelist_entries()
    target = next((e for e in entries if e['id'] == entry_id), None)
    msg, msg_type = None, 'success'

    if not target:
        msg, msg_type = '❌ 未找到该白名单条目', 'error'
    else:
        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute("UPDATE ip_whitelist SET remark=? WHERE id=?", (remark, entry_id))
            conn.commit()
            conn.close()
            log_operation('修改', 0, f'白名单备注: {target["ip"]}', f'新备注: {remark}', request.remote_addr)
            msg = f'✅ 已保存「{target["ip"]}」的备注' + ('：' + remark if remark else '（已清空）')
        except Exception as e:
            msg, msg_type = f'❌ 保存失败：{e}', 'error'

    entries = get_whitelist_entries()
    return render_template('manage_whitelist.html', entries=entries, msg=msg,
                           msg_type=msg_type, my_ip=request.remote_addr or '')


@manage_bp.route('/whitelist/delete/<int:entry_id>')
def whitelist_delete(entry_id):
    client_ip = request.remote_addr or ''
    entries = get_whitelist_entries()
    target = next((e for e in entries if e['id'] == entry_id), None)

    if target:
        # 安全保护：不允许删除自己当前所用的IP，防止把自己锁在系统外
        try:
            in_own_range = ipaddress.ip_address(client_ip) in ipaddress.ip_network(target['ip'], strict=False)
        except ValueError:
            in_own_range = client_ip == target['ip']
        if in_own_range:
            return render_template('manage_whitelist.html', entries=entries,
                                   msg=f'❌ 不能删除当前访问所用IP（{client_ip}），否则会把自己锁在系统外',
                                   msg_type='error', my_ip=client_ip)

        try:
            conn = sqlite3.connect(DB_PATH)
            c = conn.cursor()
            c.execute("DELETE FROM ip_whitelist WHERE id=?", (entry_id,))
            conn.commit()
            conn.close()
            log_operation('删除', 0, f'白名单删除IP: {target["ip"]}', '', request.remote_addr)
        except Exception:
            pass

    return redirect(url_for('manage.manage_whitelist'))