# -*- coding: utf-8 -*-
from flask import Blueprint, request, render_template, send_file, redirect, url_for, flash
import io
import os
import subprocess
import sqlite3
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment
from config import DB_PATH
from utils.helpers import get_next_xuhao
from utils.logger import log_operation
from utils.wenhao_check import find_duplicates

other_bp = Blueprint('other', __name__, url_prefix='/other')


@other_bp.route('/')
def index():
    return render_template('other.html')


@other_bp.route('/cert')
def cert():
    """证书下载页：供其他电脑导入自签证书以消除浏览器警告"""
    not_before = not_after = ''
    try:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.check_output(
            ['openssl', 'x509', '-in', os.path.join(base, 'cert.pem'), '-noout', '-dates'],
            stderr=subprocess.STDOUT, timeout=5).decode('utf-8', 'ignore')
        for line in out.splitlines():
            if line.startswith('notBefore='):
                not_before = line.split('=', 1)[1].strip()
            elif line.startswith('notAfter='):
                not_after = line.split('=', 1)[1].strip()
    except Exception:
        pass
    return render_template('cert.html', cert_not_before=not_before, cert_not_after=not_after)


@other_bp.route('/export')
def export():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    rows = c.execute('SELECT * FROM gongwen ORDER BY id').fetchall()
    conn.close()

    wb = Workbook()
    ws = wb.active
    ws.title = '公文数据'

    headers = ['序号', '文件时间', '来文机关', '文号', '文件内容', '领导批示', '批示日期', '状态', '责任部门', '一次要账', '二次要账', '备注']
    ws.append(headers)

    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    for row in rows:
        ws.append([
            row['xuhao'],
            row['file_time'],
            row['laiwen_jiguan'],
            row['wenhao'],
            row['file_content'],
            row['lingdao_pishi'],
            row['pishi_date'],
            row['zhuangtai'],
            row['zeren_bumen'],
            row['yici_yaozhang'],
            row['erci_yaozhang'],
            row['beizhu']
        ])

    for col in ws.columns:
        max_length = 0
        column_letter = col[0].column_letter
        for cell in col:
            try:
                if cell.value and len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 30)
        ws.column_dimensions[column_letter].width = adjusted_width

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    log_operation('导出', 0, f'导出 {len(rows)} 条记录', '', request.remote_addr)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'公文数据_{datetime.now().strftime("%Y%m%d")}.xlsx'
    )


@other_bp.route('/import', methods=['POST'])
def import_excel():
    file = request.files.get('file')
    if not file or file.filename == '':
        flash('请选择文件', 'error')
        return redirect(url_for('other.index'))

    if not (file.filename.lower().endswith('.xlsx') or file.filename.lower().endswith('.xls')):
        flash('请上传 Excel 文件（.xlsx 或 .xls）', 'error')
        return redirect(url_for('other.index'))

    try:
        wb = load_workbook(file.stream)
        ws = wb.active
    except Exception as e:
        flash(f'读取 Excel 文件失败：{e}', 'error')
        return redirect(url_for('other.index'))

    headers = []
    for cell in ws[1]:
        if cell.value:
            headers.append(str(cell.value).strip())
        else:
            break

    if not headers:
        flash('Excel 文件为空或格式不正确', 'error')
        return redirect(url_for('other.index'))

    required_fields = ['来文机关', '文号', '文件时间']
    missing = [f for f in required_fields if f not in headers]
    if missing:
        flash(f'Excel 缺少必需列：{", ".join(missing)}。请使用导出的模板格式。', 'error')
        return redirect(url_for('other.index'))

    col_index = {h: idx for idx, h in enumerate(headers, start=1)}

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    # BEGIN IMMEDIATE：导入期间独占写锁，避免与在线新增产生序号冲突
    conn.execute('BEGIN IMMEDIATE')
    success = 0
    fail = 0
    dup_skipped = 0          # 文号重复跳过
    dup_details = []         # 重复明细（最多显示10条）

    # 获取当前最大序号，用于自动生成序号
    max_xuhao = c.execute("SELECT MAX(xuhao) FROM gongwen").fetchone()[0]
    next_seq = (max_xuhao + 1) if max_xuhao else 1

    def get_val(field, row_data):
        idx = col_index.get(field)
        if idx is None:
            return ''
        if len(row_data) >= idx:
            val = row_data[idx - 1]
            if val is not None:
                return str(val).strip()
        return ''

    for row_idx, row_data in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        try:
            if all(cell is None or str(cell).strip() == '' for cell in row_data):
                continue

            file_time = get_val('文件时间', row_data)
            laiwen = get_val('来文机关', row_data)
            wenhao = get_val('文号', row_data)

            if not file_time and not laiwen and not wenhao:
                continue

            # ===== 文号（电报号）查重 =====
            # 规则：含数字才查；纯汉字（如"请假条"）直接放行
            hits = find_duplicates(wenhao, 'gongwen')
            if hits:
                dup_skipped += 1
                if len(dup_details) < 10:
                    dup_details.append(f"第{row_idx}行 文号「{wenhao}」")
                continue

            # ---- 序号处理 ----
            xuhao_str = get_val('序号', row_data)
            if xuhao_str:
                try:
                    xuhao = int(float(xuhao_str))
                    # 检查序号是否已存在，若存在则使用自动递增序号
                    c.execute('SELECT id FROM gongwen WHERE xuhao = ?', (xuhao,))
                    if c.fetchone():
                        xuhao = next_seq
                        next_seq += 1
                    else:
                        # 用户提供的序号不存在，直接使用，并更新next_seq
                        if xuhao >= next_seq:
                            next_seq = xuhao + 1
                except:
                    xuhao = next_seq
                    next_seq += 1
            else:
                xuhao = next_seq
                next_seq += 1
            # ---- 序号处理结束 ----

            c.execute('''
                INSERT INTO gongwen (
                    xuhao, file_time, laiwen_jiguan, wenhao, file_content,
                    lingdao_pishi, pishi_date, zhuangtai, zeren_bumen,
                    yici_yaozhang, erci_yaozhang, beizhu
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                xuhao,
                file_time,
                laiwen,
                wenhao,
                get_val('文件内容', row_data),
                get_val('领导批示', row_data),
                get_val('批示日期', row_data),
                get_val('状态', row_data) or '推进中',
                get_val('责任部门', row_data),
                get_val('一次要账', row_data),
                get_val('二次要账', row_data),
                get_val('备注', row_data)
            ))
            success += 1
        except Exception as e:
            fail += 1
            continue

    conn.commit()
    conn.close()

    log_operation(
        '导入', 0,
        f'导入 {success} 条记录',
        f'成功 {success} 条，失败 {fail} 条，跳过重复文号 {dup_skipped} 条',
        request.remote_addr
    )

    msg = f'导入完成：成功 {success} 条'
    if fail:
        msg += f'，失败 {fail} 条'
    if dup_skipped:
        msg += f'，跳过重复文号 {dup_skipped} 条'
    flash(msg, 'success' if (fail == 0 and dup_skipped == 0) else 'warning')

    if dup_details:
        more = dup_skipped - len(dup_details)
        detail_msg = '⚠️ 以下文号已存在，已跳过：\n' + '\n'.join(dup_details)
        if more > 0:
            detail_msg += f'\n……还有 {more} 条未列出'
        flash(detail_msg, 'warning')

    return redirect(url_for('other.index'))


@other_bp.route('/template')
def download_template():
    wb = Workbook()
    ws = wb.active
    ws.title = '模板'

    headers = ['序号', '文件时间', '来文机关', '文号', '文件内容', '领导批示', '批示日期', '状态', '责任部门', '一次要账', '二次要账', '备注']
    ws.append(headers)
    ws.append([1, '2026-09-03', '市发改委', '发改〔2026〕1号', '关于XXX的请示', '同意', '2026-09-03', '推进中', '综合科', '', '', ''])

    for cell in ws[1]:
        cell.font = Font(bold=True)

    for col in ws.columns:
        max_length = 0
        column_letter = col[0].column_letter
        for cell in col:
            try:
                if cell.value and len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = min(max_length + 2, 30)
        ws.column_dimensions[column_letter].width = adjusted_width

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='导入模板.xlsx'
    )
