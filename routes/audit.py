# -*- coding: utf-8 -*-
"""
审计台账（政府投资 / 采购项目审批登记）

业务背景：示例县工程项目监管的两段式链条
    1. 预算评审类（开工前）→ 示例县财政局 → 预算评审结果审核表
    2. 结算监督类（完工后）→ 示例县审计局 → 结算监督审批表

数据表：audit_taizhang
金额约定：数据库统一以「元」存储（REAL），界面按「万元」录入与展示
"""
from flask import Blueprint, request, render_template, redirect, url_for, flash, jsonify, send_file
import io
import re
from datetime import datetime

from config import DB_PATH
from utils.logger import log_operation
from utils.helpers import get_units
from utils.db import execute_query, insert_with_next_xuhao
from utils.crud import get_by_id, insert_record, update_record, delete_record
from utils.pagination import get_page_params, calc_total_pages, calc_page_range
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment

audit_bp = Blueprint('audit', __name__, url_prefix='/audit')

TABLE = 'audit_taizhang'

# ===== 业务类型定义 =====
AUDIT_TYPES = {
    'budget': {'label': '预算评审', 'unit': '示例县财政局', 'stage': '开工前', 'wenhao': '预算评审结果审核表'},
    'settle': {'label': '结算监督', 'unit': '示例县审计局', 'stage': '完工后', 'wenhao': '结算监督审批表'},
}

MONEY_FIELDS = ['gaisuan_amount', 'contract_amount', 'baoshen_amount', 'shenjian_amount', 'shending_amount']

# ===== Excel 列名 → 字段映射 =====
FIELD_MAP = {
    '序号': 'xuhao',
    '来文机关': 'laiwen_jiguan',
    '收文时间': 'shouwen_time',
    '文号': 'wenhao',
    '项目内容': 'project_content',
    '领导批示': 'lingdao_pishi',
    '登记时间': 'dengji_time',
    '项目名称': 'project_name',
    '申请单位': 'apply_unit',
    '建设单位': 'apply_unit',
    '资金来源': 'fund_source',
    '概算或可研审批金额': 'gaisuan_amount',
    '合同总金额': 'contract_amount',
    '报审金额': 'baoshen_amount',
    '审减金额': 'shenjian_amount',
    '审定金额': 'shending_amount',
    '类型': 'audit_type',
    '备注': 'beizhu',
}

EXPORT_HEADERS = [
    ('xuhao', '序号'),
    ('laiwen_jiguan', '来文机关'),
    ('shouwen_time', '收文时间'),
    ('wenhao', '文号'),
    ('audit_type', '类型'),
    ('apply_unit', '申请/建设单位'),
    ('project_name', '项目名称'),
    ('gaisuan_amount', '概算审批金额(元)'),
    ('contract_amount', '合同总金额(元)'),
    ('baoshen_amount', '报审金额(元)'),
    ('shenjian_amount', '审减金额(元)'),
    ('shending_amount', '审定金额(元)'),
    ('fund_source', '资金来源'),
    ('project_content', '项目内容'),
    ('lingdao_pishi', '领导批示'),
    ('dengji_time', '登记时间'),
    ('beizhu', '备注'),
]


# ==================== 工具函数 ====================

def wan_to_yuan(value):
    """万元（表单输入）→ 元（入库）"""
    if value is None:
        return None
    s = str(value).strip().replace(',', '').replace('，', '')
    if not s:
        return None
    try:
        return round(float(s) * 10000, 2)
    except ValueError:
        return None


def yuan_to_wan(value):
    """元 → 万元（展示，保留 6 位小数 = 精确到分，不省略）"""
    if value is None:
        return None
    try:
        return round(float(value) / 10000, 6)
    except (TypeError, ValueError):
        return None


def parse_money(value):
    """解析带单位的金额文本（Excel 导入用），统一返回元"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 2)
    s = str(value).strip().replace(',', '').replace('，', '')
    if not s:
        return None
    m = re.match(r'^(-?\d+(?:\.\d+)?)\s*(万元|元)?$', s)
    if m:
        val = float(m.group(1))
        unit = m.group(2) or '元'
    else:
        m2 = re.search(r'(-?\d+(?:\.\d+)?)', s)
        if not m2:
            return None
        val = float(m2.group(1))
        unit = '万元' if '万元' in s else '元'
    return round(val * 10000, 2) if unit == '万元' else round(val, 2)


def norm_date(value):
    """日期规范化为 YYYY-MM-DD"""
    if not value:
        return ''
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    s = str(value).strip()
    for fmt in ('%Y-%m-%d', '%Y/%m/%d', '%Y.%m.%d', '%Y年%m月%d日'):
        try:
            return datetime.strptime(s, fmt).strftime('%Y-%m-%d')
        except ValueError:
            continue
    return s


def calc_rate(shenjian, baoshen):
    """审减率 %"""
    try:
        if baoshen and shenjian is not None and float(baoshen) > 0:
            return round(float(shenjian) / float(baoshen) * 100, 2)
    except (TypeError, ValueError):
        pass
    return None


# 从项目内容中提取结构化字段的正则
RE_PROJECT_NAME = re.compile(r'项目名称[：:]\s*([^\n]+)')
RE_APPLY_UNIT = re.compile(r'(?:申请单位|建设单位|实施单位)[：:]\s*([^\n]+)')
RE_NAME_LINE = re.compile(r'^\s*项目名称[：:][^\n]*\n?', re.M)


def extract_from_content(content):
    """从项目内容全文中提取项目名称与申请/建设单位（用于自动识别）"""
    if not content:
        return '', ''
    name = RE_PROJECT_NAME.search(content)
    unit = RE_APPLY_UNIT.search(content)
    return (name.group(1).strip() if name else '',
            unit.group(1).strip() if unit else '')


def strip_name_line(content):
    """展示用：去掉项目内容中与合并列顶部重复的「项目名称：…」一行"""
    if not content:
        return ''
    return RE_NAME_LINE.sub('', content, count=1).strip()


def inject_review_unit(body, shenhe_unit):
    """展示用：把「评审单位：…」一行插入项目内容正文（申请单位行之后）"""
    if not shenhe_unit or not body or '评审单位' in body:
        return body
    lines = body.split('\n')
    idx = None
    for i, ln in enumerate(lines):
        if re.match(r'^(申请单位|建设单位|实施单位)[：:]', ln.strip()):
            idx = i
            break
    if idx is None:
        return '评审单位：' + shenhe_unit + '\n' + body
    lines.insert(idx + 1, '评审单位：' + shenhe_unit)
    return '\n'.join(lines)


def get_next_xuhao():
    try:
        result = execute_query(f"SELECT MAX(xuhao) FROM {TABLE}", fetch_one=True)
        return 1 if result is None or result[0] is None else int(result[0]) + 1
    except Exception:
        return 1


def build_stats(conditions, params):
    """顶部统计：总数、分类条数、报审/审减合计、综合审减率"""
    where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    stats = {
        'total': 0,
        'budget_count': 0,
        'settle_count': 0,
        'sum_baoshen': 0.0,
        'sum_shenjian': 0.0,
        'rate': None,
    }
    try:
        row = execute_query(
            f"SELECT COUNT(*), COALESCE(SUM(baoshen_amount),0), COALESCE(SUM(shenjian_amount),0) "
            f"FROM {TABLE}{where}", params, fetch_one=True)
        if row:
            stats['total'] = row[0] or 0
            stats['sum_baoshen'] = float(row[1] or 0)
            stats['sum_shenjian'] = float(row[2] or 0)
        rows = execute_query(
            f"SELECT audit_type, COUNT(*) FROM {TABLE}{where} GROUP BY audit_type",
            params, fetch_all=True) or []
        for r in rows:
            key = (r[0] or '') + '_count'
            if key in stats:
                stats[key] = r[1] or 0
        stats['rate'] = calc_rate(stats['sum_shenjian'], stats['sum_baoshen'])
    except Exception:
        pass
    return stats


def decorate(rows):
    """为每行补充展示用字段（万元、审减率、类型标签）"""
    result = []
    for row in rows:
        d = dict(row)
        for f in MONEY_FIELDS:
            d[f + '_wan'] = yuan_to_wan(d.get(f))
        d['rate'] = calc_rate(d.get('shenjian_amount'), d.get('baoshen_amount'))
        info = AUDIT_TYPES.get(d.get('audit_type'), {})
        d['type_label'] = info.get('label', '未分类')
        d['shenhe_unit'] = d.get('shenhe_unit') or info.get('unit', '')
        body = strip_name_line(d.get('project_content'))
        d['project_content_body'] = inject_review_unit(body, d['shenhe_unit'])
        result.append(d)
    return result


# ==================== 列表页 ====================

@audit_bp.route('/')
def index():
    query = request.args.get('q', '').strip()
    filter_type = request.args.get('type', '').strip()
    filter_unit = request.args.get('unit', '').strip()
    page, per_page, offset = get_page_params(request.args)

    conditions = []
    params = []

    if query:
        like = f'%{query}%'
        conditions.append(
            "(wenhao LIKE ? OR laiwen_jiguan LIKE ? OR project_content LIKE ? OR "
            "lingdao_pishi LIKE ? OR project_name LIKE ? OR apply_unit LIKE ?)"
        )
        params.extend([like] * 6)
    if filter_type in AUDIT_TYPES:
        conditions.append("audit_type = ?")
        params.append(filter_type)
    if filter_unit:
        conditions.append("laiwen_jiguan = ?")
        params.append(filter_unit)

    where_clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    total_count = 0
    rows = []
    try:
        total_count = execute_query(
            f"SELECT COUNT(*) FROM {TABLE}{where_clause}", params, fetch_one=True)[0] or 0
        total_pages = calc_total_pages(total_count, per_page)
        if page > total_pages:
            page = total_pages
            offset = (page - 1) * per_page
        rows = execute_query(
            f"SELECT * FROM {TABLE}{where_clause} "
            f"ORDER BY CAST(xuhao AS INTEGER) DESC, id DESC LIMIT ? OFFSET ?",
            params + [per_page, offset], fetch_all=True) or []
    except Exception as e:
        flash(f'❌ 台账读取失败：{e}', 'error')
        total_pages = 1

    page_range = calc_page_range(page, total_pages)
    stats = build_stats(conditions, params)

    return render_template(
        'audit.html',
        rows=decorate(rows),
        query=query,
        filter_type=filter_type,
        filter_unit=filter_unit,
        audit_types=AUDIT_TYPES,
        stats=stats,
        total_count=total_count,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        page_range=page_range,
        next_xuhao=get_next_xuhao(),
        today=datetime.now().strftime('%Y-%m-%d'),
        units=get_units(),
    )


# ==================== 新增 / 编辑 ====================

def collect_form(form, wan=True):
    """从请求中提取字段；wan=True 表示金额输入单位为万元"""
    conv = wan_to_yuan if wan else parse_money

    audit_type = (form.get('audit_type') or 'budget').strip()
    if audit_type not in AUDIT_TYPES:
        audit_type = 'budget'

    wenhao = (form.get('wenhao') or '').strip()
    if not wenhao:
        wenhao = AUDIT_TYPES[audit_type]['wenhao']

    project_content = (form.get('project_content') or '').strip()

    # 项目名称 / 申请单位未填时，从项目内容中自动识别
    auto_name, auto_unit = extract_from_content(project_content)
    project_name = (form.get('project_name') or '').strip() or auto_name
    apply_unit = (form.get('apply_unit') or '').strip() or auto_unit

    data = {
        'laiwen_jiguan': (form.get('laiwen_jiguan') or '').strip(),
        'shouwen_time': norm_date(form.get('shouwen_time')),
        'wenhao': wenhao,
        'audit_type': audit_type,
        'shenhe_unit': (form.get('shenhe_unit') or AUDIT_TYPES[audit_type]['unit']).strip(),
        'apply_unit': apply_unit,
        'project_name': project_name,
        'gaisuan_amount': conv(form.get('gaisuan_amount')),
        'contract_amount': conv(form.get('contract_amount')),
        'baoshen_amount': conv(form.get('baoshen_amount')),
        'shenjian_amount': conv(form.get('shenjian_amount')),
        'shending_amount': conv(form.get('shending_amount')),
        'fund_source': (form.get('fund_source') or '').strip(),
        'project_content': project_content,
        'lingdao_pishi': (form.get('lingdao_pishi') or '').strip(),
        'dengji_time': norm_date(form.get('dengji_time')),
        'beizhu': (form.get('beizhu') or '').strip(),
    }
    return data


@audit_bp.route('/add', methods=['GET', 'POST'])
def add():
    today = datetime.now().strftime('%Y-%m-%d')
    if request.method == 'POST':
        data = collect_form(request.form)
        # 序号由服务端原子分配，忽略表单预填值，避免多用户同时新增时重复
        success, new_id, error = insert_with_next_xuhao(TABLE, data)
        if success:
            log_operation('新增', new_id, f'审计台账 #{new_id}', '', request.remote_addr)
            flash('✅ 审计台账记录已添加', 'success')
        else:
            flash(f'❌ 添加失败：{error}', 'error')
        return redirect(url_for('audit.index'))

    return render_template('audit_edit.html', row=None, today=today,
                           next_xuhao=get_next_xuhao(), audit_types=AUDIT_TYPES,
                           money_fields=MONEY_FIELDS)


@audit_bp.route('/add_ajax', methods=['POST'])
def add_ajax():
    data = request.json
    if not data:
        return jsonify({'success': False, 'message': '数据为空'}), 400
    if not data.get('laiwen_jiguan') and not data.get('project_content'):
        return jsonify({'success': False,
                        'message': '来文机关或项目内容至少填一项'}), 400

    payload = collect_form(data)
    # 序号由服务端原子分配，忽略表单预填值，避免多用户同时新增时重复
    success, new_id, error = insert_with_next_xuhao(TABLE, payload)
    if success:
        log_operation('新增', new_id, f'审计台账 #{new_id}', '', request.remote_addr)
        return jsonify({'success': True, 'message': '台账记录已添加', 'id': new_id})
    return jsonify({'success': False, 'message': error}), 500


@audit_bp.route('/edit/<int:id>', methods=['GET', 'POST'])
def edit(id):
    today = datetime.now().strftime('%Y-%m-%d')
    row = get_by_id(TABLE, id)
    if not row:
        flash('记录不存在', 'error')
        return redirect(url_for('audit.index'))

    if request.method == 'POST':
        data = collect_form(request.form)
        # ===== 序号重复校验（编辑时）=====
        xuhao_raw = (request.form.get('xuhao') or '').strip()
        target_xuhao = row.get('xuhao')
        if xuhao_raw:
            try:
                candidate = int(float(xuhao_raw))
            except ValueError:
                candidate = row.get('xuhao')
            if str(candidate) != str(row.get('xuhao')):
                dup = execute_query(f"SELECT id FROM {TABLE} WHERE xuhao = ? AND id != ?",
                                    (candidate, id), fetch_one=True)
                if dup:
                    flash(f'❌ 序号 {candidate} 已被其他记录占用，未保存。', 'error')
                    return redirect(url_for('audit.edit', id=id))
            target_xuhao = candidate
        data['xuhao'] = target_xuhao

        success, error = update_record(TABLE, id, data)
        if success:
            log_operation('编辑', id, f'审计台账 #{id}', '', request.remote_addr)
            flash('✅ 台账记录已更新', 'success')
        else:
            flash(f'❌ 更新失败：{error}', 'error')
        return redirect(url_for('audit.index'))

    r = dict(row)
    for f in MONEY_FIELDS:
        r[f + '_wan'] = yuan_to_wan(r.get(f))
    return render_template('audit_edit.html', row=r, today=today,
                           next_xuhao=r.get('xuhao'), audit_types=AUDIT_TYPES,
                           money_fields=MONEY_FIELDS)


# ==================== 删除 ====================

@audit_bp.route('/delete/<int:id>')
def delete(id):
    success, error = delete_record(TABLE, id)
    if success:
        log_operation('删除', id, f'审计台账 #{id}', '', request.remote_addr)
        return jsonify({'success': True, 'message': '已删除 1 条台账记录'})
    return jsonify({'success': False, 'message': error}), 500


@audit_bp.route('/batch_delete', methods=['POST'])
def batch_delete():
    data = request.json or {}
    ids = data.get('ids', [])
    if not ids:
        return jsonify({'success': False, 'message': '请选择要删除的记录'}), 400

    deleted = 0
    failed = []
    for rid in ids:
        success, error = delete_record(TABLE, rid)
        if success:
            deleted += 1
            log_operation('删除', rid, f'审计台账 #{rid}', '', request.remote_addr)
        else:
            failed.append(rid)
    msg = f'已删除 {deleted} 条台账记录'
    if failed:
        msg += f'，{len(failed)} 条失败'
    return jsonify({'success': deleted > 0, 'message': msg})


# ==================== 导入 / 导出 ====================

@audit_bp.route('/export')
def export():
    rows = execute_query(
        f"SELECT * FROM {TABLE} ORDER BY CAST(xuhao AS INTEGER) ASC, id ASC",
        fetch_all=True) or []

    wb = Workbook()
    ws = wb.active
    ws.title = '审计台账'

    for idx, (_, title) in enumerate(EXPORT_HEADERS, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center', vertical='center')

    for r_idx, row in enumerate(rows, start=2):
        d = dict(row)
        for c_idx, (field, _) in enumerate(EXPORT_HEADERS, start=1):
            value = d.get(field)
            if field == 'audit_type':
                value = AUDIT_TYPES.get(value, {}).get('label', value or '')
            ws.cell(row=r_idx, column=c_idx, value=value)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"审计台账_{datetime.now().strftime('%Y%m%d')}.xlsx"
    return send_file(buf, as_attachment=True, download_name=filename,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@audit_bp.route('/download_template')
def download_template():
    wb = Workbook()
    ws = wb.active
    ws.title = '审计台账'
    for idx, (_, title) in enumerate(EXPORT_HEADERS, start=1):
        cell = ws.cell(row=1, column=idx, value=title)
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center', vertical='center')
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name='审计台账_导入模板.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')


@audit_bp.route('/import', methods=['POST'])
def import_excel():
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'success': False, 'message': '请选择要导入的 Excel 文件'}), 400

    try:
        wb = load_workbook(file, data_only=True)
    except Exception as e:
        return jsonify({'success': False, 'message': f'文件读取失败：{e}'}), 400

    ws = wb.active
    headers = []
    for cell in ws[1]:
        headers.append(str(cell.value).strip() if cell.value is not None else '')

    col_field = {}
    for idx, h in enumerate(headers):
        if h in FIELD_MAP:
            col_field[idx] = FIELD_MAP[h]

    if not col_field:
        return jsonify({'success': False, 'message': '未识别到有效列，请使用系统导出的模板'}), 400

    imported = 0
    skipped = 0

    for row in ws.iter_rows(min_row=2, values_only=True):
        if all(v is None or str(v).strip() == '' for v in row):
            continue
        payload = {
            'laiwen_jiguan': '', 'shouwen_time': '', 'wenhao': '', 'audit_type': 'budget',
            'shenhe_unit': '', 'apply_unit': '', 'project_name': '', 'gaisuan_amount': None,
            'contract_amount': None, 'baoshen_amount': None, 'shenjian_amount': None,
            'shending_amount': None, 'fund_source': '', 'project_content': '',
            'lingdao_pishi': '', 'dengji_time': '', 'beizhu': '',
        }
        for idx, field in col_field.items():
            if idx >= len(row):
                continue
            value = row[idx]
            if value is None:
                continue
            if field in MONEY_FIELDS:
                payload[field] = parse_money(value)
            elif field in ('shouwen_time', 'dengji_time'):
                payload[field] = norm_date(value)
            elif field == 'xuhao':
                try:
                    payload['xuhao'] = int(float(str(value).strip()))
                except (TypeError, ValueError):
                    payload['xuhao'] = None
            elif field == 'audit_type':
                text = str(value).strip()
                if '结算' in text:
                    payload['audit_type'] = 'settle'
                elif '预算' in text:
                    payload['audit_type'] = 'budget'
                else:
                    payload['audit_type'] = 'budget'
            else:
                payload[field] = str(value).strip()

        if not payload.get('laiwen_jiguan') and not payload.get('project_name') \
                and not payload.get('project_content'):
            skipped += 1
            continue

        provided_xuhao = payload.get('xuhao')
        if provided_xuhao:
            hit = execute_query(f"SELECT id FROM {TABLE} WHERE xuhao = ?", (provided_xuhao,), fetch_one=True)
            if hit:
                payload.pop('xuhao', None)

        auto_xuhao = not payload.get('xuhao')
        if auto_xuhao:
            payload.pop('xuhao', None)

        audit_type = payload.get('audit_type', 'budget')
        if not payload.get('shenhe_unit'):
            payload['shenhe_unit'] = AUDIT_TYPES[audit_type]['unit']
        if not payload.get('wenhao'):
            payload['wenhao'] = AUDIT_TYPES[audit_type]['wenhao']

        if auto_xuhao:
            # 序号由服务端原子分配，避免与在线新增并发冲突
            success, new_id, error = insert_with_next_xuhao(TABLE, payload)
        else:
            success, new_id, error = insert_record(TABLE, payload)
        if success:
            imported += 1
            log_operation('导入', new_id, f'审计台账 #{new_id}', '', request.remote_addr)
        else:
            skipped += 1

    msg = f'导入完成：成功 {imported} 条'
    if skipped:
        msg += f'，跳过 {skipped} 条'
    return jsonify({'success': True, 'message': msg})
