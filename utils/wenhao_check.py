# -*- coding: utf-8 -*-
"""文号（电报号）重复检测

规则：
  - 含数字   → 视为正式文号，查重（如 县委256、db001、发改〔2026〕1号）
  - 纯汉字   → 说明性文字，不查重（如 请假条、公章笺、常务会议题单）

台账对应关系：
  - gongwen     公文跟踪台账      表 gongwen
  - paper       纸质签批台账      表 lingdao_pishi where sign_type='paper'
  - electronic  电子签批台账      表 lingdao_pishi where sign_type='electronic'

查重范围：
  - 纸质、电子：只查本台账
  - 跟踪：查本台账 + 纸质 + 电子（因为纸质/电子可通过"跟踪"按钮写入跟踪台账）
"""
import re
from utils.db import get_connection

# 台账 key -> (表名, 附加WHERE条件, 中文名)
LEDGERS = {
    'gongwen':    ('gongwen',       None,                      '公文跟踪台账'),
    'paper':      ('lingdao_pishi', "sign_type='paper'",       '纸质签批台账'),
    'electronic': ('lingdao_pishi', "sign_type='electronic'",  '电子签批台账'),
}

# 各台账新增时的查重范围（含自己）
SCOPE_RULES = {
    'paper':      ['paper'],
    'electronic': ['electronic'],
    'gongwen':    ['gongwen', 'paper', 'electronic'],
}

# 含数字 → 视为正式文号 → 查重
_HAS_DIGIT = re.compile(r'\d')


def is_formal_wenhao(wenhao):
    """判断是否为'正式文号'（值得查重的）。
    含数字 → True；纯汉字/空 → False"""
    if not wenhao:
        return False
    return bool(_HAS_DIGIT.search(wenhao.strip()))


def normalize(no):
    """统一规范化：去空格 + 转大写（大小写不敏感）"""
    return (no or '').strip().upper()


def find_duplicates(wenhao, scope, exclude_id=None, exclude=None, conn=None):
    """
    查找重复文号。

    参数：
      wenhao     待检测文号
      scope      当前台账：'gongwen' / 'paper' / 'electronic'
      exclude_id 编辑时排除自身 id
      exclude    (ledger_key, id) 元组，跟踪联动时排除来源记录
      conn       可选：复用调用方连接（在写锁事务内校验时传入）

    返回：
      list[dict]，每项含 ledger / label / id / wenhao
    """
    no = normalize(wenhao)

    # 非正式文号（纯汉字或空）→ 直接放行，不查重
    if not no or not is_formal_wenhao(wenhao):
        return []

    if scope not in SCOPE_RULES:
        return []

    own_conn = conn is None
    conn = conn if conn is not None else get_connection()
    hits = []
    try:
        for key in SCOPE_RULES[scope]:
            table, cond, label = LEDGERS[key]
            sql = f"SELECT id, wenhao FROM {table} WHERE UPPER(TRIM(IFNULL(wenhao,''))) = ?"
            params = [no]
            if cond:
                sql += f" AND {cond}"
            # 编辑场景：只排除当前台账自己这条
            if exclude_id and key == scope:
                sql += " AND id != ?"
                params.append(exclude_id)
            # 跟踪联动场景：排除来源那条
            if exclude and key == exclude[0]:
                sql += " AND id != ?"
                params.append(exclude[1])

            for row in conn.execute(sql, params).fetchall():
                hits.append({
                    'ledger': key,
                    'label': label,
                    'id': row['id'],
                    'wenhao': row['wenhao'],
                })
    finally:
        if own_conn:
            conn.close()

    return hits


def make_dup_guard(wenhao, scope, exclude_id=None, exclude=None):
    """生成锁内查重回调，供 insert_with_next_xuhao(precheck=...) 使用。
    返回 precheck(conn) -> 错误消息或 None。"""
    def _check(conn):
        hits = find_duplicates(wenhao, scope, exclude_id=exclude_id,
                               exclude=exclude, conn=conn)
        if hits:
            return f'文号「{wenhao}」已存在：{build_tip(hits)}，不能重复添加。'
        return None
    return _check


def build_tip(hits):
    """把重复条目拼成一句人话"""
    if not hits:
        return ''
    return '、'.join(f"{h['label']} #{h['id']}（{h['wenhao']}）" for h in hits)