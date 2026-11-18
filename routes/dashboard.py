# -*- coding: utf-8 -*-
from flask import Blueprint, render_template
import sqlite3
from config import DB_PATH
from utils import keshi

dashboard_bp = Blueprint('dashboard', __name__, url_prefix='/')


@dashboard_bp.route('/')
def index():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()

    # 签批记录统计（按渠道一次分组查询，避免多次全表扫描）
    sign_counts = {'paper': 0, 'electronic': 0}
    for row in c.execute("SELECT sign_type, COUNT(*) FROM lingdao_pishi GROUP BY sign_type").fetchall():
        key = (row[0] or 'paper').strip()
        sign_counts[key] = sign_counts.get(key, 0) + int(row[1] or 0)
    paper_count = sign_counts.get('paper', 0)
    electronic_count = sign_counts.get('electronic', 0)
    lingdao_count = paper_count + electronic_count

    # 督办总数
    result = c.execute("SELECT COUNT(*) FROM gongwen").fetchone()
    gongwen_total = int(result[0]) if result and result[0] is not None else 0

    # 各状态数量
    status_list = ['已办结', '推进中', '存在问题', '忽略']
    status_counts = {}
    for status in status_list:
        count = c.execute("SELECT COUNT(*) FROM gongwen WHERE zhuangtai = ?", (status,)).fetchone()[0]
        status_counts[status] = int(count) if count is not None else 0

    # 图表数据（拆分为独立变量）
    chart_labels = ['已办结', '推进中', '存在问题', '忽略']
    chart_values = [
        int(status_counts.get('已办结', 0)),
        int(status_counts.get('推进中', 0)),
        int(status_counts.get('存在问题', 0)),
        int(status_counts.get('忽略', 0))
    ]
    chart_colors = ['#27ae60', '#3498db', '#e74c3c', '#95a5a6']

    # 黄色预警
    yellow_list = c.execute('''
        SELECT id, xuhao, laiwen_jiguan, wenhao, file_content, pishi_date,
               julianday('now') - julianday(pishi_date) as days_passed
        FROM gongwen
        WHERE zhuangtai = '推进中'
          AND pishi_date IS NOT NULL AND pishi_date != ''
          AND julianday('now') - julianday(pishi_date) > 3
          AND (yici_yaozhang IS NULL OR yici_yaozhang = '')
        ORDER BY pishi_date ASC
        LIMIT 10
    ''').fetchall()

    # 红色预警
    red_list = c.execute('''
        SELECT id, xuhao, laiwen_jiguan, wenhao, file_content, pishi_date,
               julianday('now') - julianday(pishi_date) as days_passed
        FROM gongwen
        WHERE zhuangtai = '存在问题'
          AND pishi_date IS NOT NULL AND pishi_date != ''
          AND julianday('now') - julianday(pishi_date) > 3
        ORDER BY pishi_date ASC
        LIMIT 10
    ''').fetchall()

    conn.close()

    # 来文登记（送达即计时）：首页待办面板三组
    keshi_lists = keshi.dashboard_lists()

    print("✅ 仪表盘数据加载成功")
    print(f"  签批记录: {lingdao_count}（纸质 {paper_count} / 电子 {electronic_count}）, 督办总数: {gongwen_total}")
    print(f"  状态分布: {chart_values}")

    # ⭐ 确保所有变量都传递
    return render_template(
        'dashboard.html',
        lingdao_count=lingdao_count,
        paper_count=paper_count,
        electronic_count=electronic_count,
        gongwen_total=gongwen_total,
        status_counts=status_counts,
        chart_labels=chart_labels,
        chart_values=chart_values,
        chart_colors=chart_colors,
        yellow_list=yellow_list,
        red_list=red_list,
        keshi_lists=keshi_lists
    )