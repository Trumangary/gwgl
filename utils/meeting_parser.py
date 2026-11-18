# -*- coding: utf-8 -*-
"""
会议信息解析器
- 本地规则始终执行（无网络环境可用）
- AI 可用时叠加使用，AI 优先、本地补充
- 输出结构对齐前端 meeting.html：{title, time, location, leaders[], units[]}

成员识别规则：
  【明确领导关键词】→ 人名 → leaders
  【明确单位关键词】→ 单位 → units
  【混合关键词】    → 逐项判断
  【集合词展开】    → "各镇"→6镇；"各镇区"→6镇+开发区
  【别名归并】      → "商务"→"发改局"（一套人马多块牌子）
  【单位规范化】    → "开发区主管副职"→"开发区"
"""
import re
from datetime import datetime

from config import (
    ALL_TOWNS, ZONE_UNITS,
    TOWN_TRIGGERS, TOWN_ZONE_TRIGGERS,
    UNIT_ALIAS,
)


# ==================== 集合词展开 + 别名归并 + 单位规范化 ====================
def normalize_unit_name(u):
    """把带职务/修饰尾巴的单位名规整成标准名。"""
    if not u:
        return u
    for known in sorted(ALL_TOWNS + ZONE_UNITS, key=len, reverse=True):
        if known in u:
            return known
    return u


def expand_units(units):
    """
    把「各镇」「各镇区」展开成具体乡镇；把「商务」「工信」归并成「发改局」；
    再做去重 + 排序。幂等。
    """
    expanded, seen = [], set()

    for u in units or []:
        u = (u or '').strip().strip('、,，;； ')
        if not u:
            continue

        # ① 带区集合词（更具体，先判）
        if any(t in u for t in TOWN_ZONE_TRIGGERS):
            for t in ALL_TOWNS + ZONE_UNITS:
                if t not in seen:
                    seen.add(t)
                    expanded.append(t)
            continue

        # ② 纯镇集合词
        if any(t in u for t in TOWN_TRIGGERS):
            for t in ALL_TOWNS:
                if t not in seen:
                    seen.add(t)
                    expanded.append(t)
            continue

        # ③ 别名归并
        u = UNIT_ALIAS.get(u, u)

        # ④ 单位名规范化
        u = normalize_unit_name(u)

        if u in seen:
            continue
        seen.add(u)
        expanded.append(u)

    # 排序：乡镇 → 开发区 → 其他（保持原顺序）
    order_key = {name: i for i, name in enumerate(ALL_TOWNS + ZONE_UNITS)}

    def _sort_key(x):
        return (0, order_key[x]) if x in order_key else (1, 0)

    head = sorted([u for u in expanded if u in order_key], key=_sort_key)
    tail = [u for u in expanded if u not in order_key]
    return head + tail


def ensure_town_coverage(units, raw_text=''):
    """原文出现「各镇」类集合词时，确保乡镇全部进入 units。幂等。

    背景：AI 模型常把「各镇服务中心主任」「各乡镇分管负责同志」这类
    集合表述整条丢弃（实测 Qwen2.5-7B 会直接不返回），导致签到表
    全部乡镇缺失。此处以原文为准做兜底补全，不依赖模型是否听话。
    """
    if not raw_text:
        return units

    has_zone = any(t in raw_text for t in TOWN_ZONE_TRIGGERS)
    has_town = has_zone or any(t in raw_text for t in TOWN_TRIGGERS)
    if not has_town:
        return units

    target = list(ALL_TOWNS) + (list(ZONE_UNITS) if has_zone else [])
    result = expand_units(units)
    missing = [name for name in target if name not in result]
    if not missing:
        return result
    return expand_units(result + missing)


def dedupe_units(units):
    """裁掉单位名尾部的职务后缀，并按裁剪后的名称去重（保留首个）。

    不同模型对「××局分管负责同志」的处理不一致：有的裁、有的留，
    合并后会出现「××局」与「××局分管负责同志」两条近似重复项。
    统一在此收敛。
    """
    out, seen = [], set()
    for u in units or []:
        u = (u or '').strip()
        # 括号补充说明整体忽略（如「住建局（综合执法）」→「住建局」）
        u = re.sub(r'[（(][^（()）]*[)）]', '', u)
        # 清理残留的半个括号
        u = re.sub(r'[（(][^（()）]*$', '', u).strip()
        u = re.sub(r'^[^（()）]*[)）]', '', u).strip()
        u = _UNIT_TAIL_SUFFIX.sub('', u).strip(' 、，,;；')
        u = _UNIT_TAIL_RESIDUE.sub('', u).strip(' 、，,;；')
        # 单位内部科室归并到单位主体（如「发改局相关科室」→「发改局」）
        u = _UNIT_SECTION.sub('', u).strip(' 、，,;；')
        if not u or u in seen:
            continue
        seen.add(u)
        out.append(u)
    return out


# ==================== 本地规则解析 ====================
def parse_meeting_local(raw_content):
    if not raw_content:
        return {'title': '', 'time': '', 'location': '', 'leaders': [], 'units': []}

    text = raw_content.strip()
    lines = [l.strip() for l in text.split('\n') if l.strip()]

    leaders, units = _extract_members(text)
    units = ensure_town_coverage(expand_units(dedupe_units(units)), text)
    return {
        'title':    _extract_title(text, lines),
        'time':     _extract_time(text),
        'location': _extract_location(text),
        'leaders':  leaders,
        'units':    units,
    }


def _extract_title(text, lines):
    m = re.search(r'会议名称\s*[：:]\s*([^\n]+)', text)
    if m:
        return m.group(1).strip()
    patterns = [
        r'关于(?:召开|举办|举行)(.+?)的(?:通知|函|方案)',
        r'(.+?会议)(?:通知|安排|议程)',
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            return m.group(0).strip()
    if lines:
        first = lines[0]
        if len(first) <= 50 and ('会议' in first or '通知' in first or '关于' in first):
            return first
    return ''


def _extract_time(text):
    m = re.search(r'(?:会议)?时间\s*[：:]\s*([^\n]+)', text)
    raw = m.group(1).strip() if m else ''
    if not raw:
        m = re.search(r'\d{4}\s*[年\-/]\s*\d{1,2}\s*[月\-/]\s*\d{1,2}\s*日?', text)
        if m:
            raw = m.group(0)
        else:
            m = re.search(r'\d{1,2}\s*月\s*\d{1,2}\s*日', text)
            raw = m.group(0) if m else ''
    return _normalize_time(raw)


def _normalize_time(s):
    if not s:
        return ''
    s = s.strip()
    year = month = day = None
    m = re.search(r'(\d{4})\s*[年\-/]\s*(\d{1,2})\s*[月\-/]\s*(\d{1,2})', s)
    if m:
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = re.search(r'(\d{1,2})\s*月\s*(\d{1,2})\s*日', s)
        if m:
            month, day = int(m.group(1)), int(m.group(2))
            year = datetime.now().year
    hour = minute = None
    m = re.search(r'(\d{1,2})\s*[：:]\s*(\d{2})', s)
    if m:
        hour, minute = int(m.group(1)), int(m.group(2))
    else:
        m = re.search(r'(\d{1,2})\s*[点时]', s)
        if m:
            hour, minute = int(m.group(1)), 0
    if hour is not None:
        if any(k in s for k in ('下午', '晚上')) and hour < 12:
            hour += 12
        elif any(k in s for k in ('上午', '早上', '凌晨')) and hour == 12:
            hour = 0
    if year and month and day:
        if hour is not None:
            return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}"
        return f"{year:04d}-{month:02d}-{day:02d}"
    if hour is not None:
        return f"{hour:02d}:{minute:02d}"
    return s


def _extract_location(text):
    m = re.search(r'(?:会议)?地点\s*[：:]\s*([^\n]+)', text)
    if m:
        return m.group(1).strip()
    m = re.search(r'在([^\s，,。；;\n]+?(?:会议室|会场|礼堂|报告厅|办公室|大厅))', text)
    if m:
        return m.group(1).strip()
    return ''


# ==================== 成员识别 ====================
_LEADER_KEYWORDS = ('参会领导', '出席领导', '参加领导', '参会对象')

_UNIT_KEYWORDS = (
    '参会单位', '出席单位', '参加单位', '列席单位',
    '参会部门', '参加部门', '参会科室',
)

_MIXED_KEYWORDS = (
    '参会人员', '参加人员', '出席人员',
    '参会人', '参加人', '出席人',
)


def _extract_members(text):
    leaders, units = [], []
    seen_l, seen_u = set(), set()

    # 1. 明确领导关键词
    pattern = r'(?:' + '|'.join(_LEADER_KEYWORDS) + r')' \
              r'\s*[：:]\s*([^\n]+(?:\n(?![^\n]*[：:])[^\n]+)*)'
    for m in re.finditer(pattern, text):
        for name in _split_person_names(m.group(1)):
            if name not in seen_l:
                seen_l.add(name)
                leaders.append(name)

    # 2. 明确单位关键词
    pattern = r'(?:' + '|'.join(_UNIT_KEYWORDS) + r')' \
              r'\s*[：:]\s*([^\n]+(?:\n(?![^\n]*[：:])[^\n]+)*)'
    for m in re.finditer(pattern, text):
        for unit in _split_unit_names(m.group(1)):
            if unit not in seen_u:
                seen_u.add(unit)
                units.append(unit)

    # 3. 混合关键词：逐项判断
    pattern = r'(?:' + '|'.join(_MIXED_KEYWORDS) + r')' \
              r'\s*[：:]\s*([^\n]+(?:\n(?![^\n]*[：:])[^\n]+)*)'
    for m in re.finditer(pattern, text):
        for item in _split_mixed_items(m.group(1)):
            if _is_unit(item):
                if item not in seen_u:
                    seen_u.add(item)
                    units.append(item)
            else:
                name = _strip_title_suffix(item)
                if 2 <= len(name) <= 4 and re.match(r'^[\u4e00-\u9fa5]+$', name):
                    if name not in seen_l:
                        seen_l.add(name)
                        leaders.append(name)

    # 4. 无关键词兜底：成串顿号分隔的单位名录（通知常直接粘一段名单）
    for unit in _extract_bare_units(text):
        if unit not in seen_u:
            seen_u.add(unit)
            units.append(unit)

    return leaders, units


# 单位名尾部的职务/人员后缀（裁剪后保留单位主体）
_UNIT_TAIL_SUFFIX = re.compile(
    r'(?:主要[及和]?分管负责同志|主要[及和]?主要负责同志'
    r'|分管负责同志|主要负责同志|负责同志|分管领导|主要负责人|负责人|等)$'
)

# 后缀裁剪后可能残留的连接性尾巴（如「发改局主要及」）
_UNIT_TAIL_RESIDUE = re.compile(r'(?:主要[及和]?|分管)$')

# 单位内部科室后缀：「发改局相关科室」「财政局各科室」「局内设股室」
# 这类条目不是独立参会单位，归并到单位主体，与已有单位自然去重。
_UNIT_SECTION = re.compile(r'(?:相关|有关|各|内设|所属|直属)*\s*(?:科室|股室)$')


def _extract_bare_units(text):
    """识别没有「参会单位：」等引导词、却成串顿号分隔的单位名录。

    仅当同一句段内出现 ≥3 个以单位后缀结尾的片段时才采纳，
    避免把正文里的排比句误判为参会单位。
    """
    found = []
    for chunk in re.split(r'[\n。；;]', text or ''):
        chunk = chunk.strip()
        if not chunk or ('、' not in chunk and '，' not in chunk):
            continue
        # 带冒号的段已由关键词规则处理，跳过以免重复
        if re.search(r'[：:]', chunk):
            continue
        parts = [p.strip(' 。.、，,') for p in re.split(r'[、，,]', chunk) if p.strip()]
        if len(parts) < 3:
            continue
        hits = [p for p in parts if 2 <= len(p) <= 40 and _is_unit(p)]
        if len(hits) < 3 or len(hits) / float(len(parts)) < 0.7:
            continue
        for p in parts:
            p = _UNIT_TAIL_SUFFIX.sub('', p).strip()
            p = _UNIT_TAIL_RESIDUE.sub('', p).strip()
            if 2 <= len(p) <= 40 and _is_unit(p):
                found.append(p)
    return found


# 单位后缀词：出现即判为单位
_UNIT_SUFFIXES = (
    '局', '委', '部', '办', '公司', '中心', '院', '会', '社', '校',
    '科', '所', '站', '队', '行', '集团', '室', '处', '厅',
    '镇', '区', '县', '市', '省',
    '委员会', '协会', '基金会', '学校', '医院', '中学', '小学', '大学',
    '股份', '有限责任', '分公司', '子公司', '合作社', '工作室',
    # ★ 新增：机构简称常见结尾
    '联',   # 残联、妇联、工商联、侨联
    '协',   # 政协、科协、作协、消协
    '馆',   # 档案馆、博物馆、图书馆、县宾馆
)


# 常见短单位名（无后缀或后缀不在表里，用白名单兜底）
_SHORT_UNIT_WHITELIST = {
    # 央企 / 国企简称
    '中石油', '中石化', '中移动', '中联通', '中电信', '中烟草',
    '中邮政', '中储粮', '国网', '南网', '中车', '中船', '铁塔',
    # 学校 / 医院简称
    '武中', '职教中心', '县医院', '一中', '二中', '三中',
    '实验小学', '实验中学', '职业中学', '县一中', '县二中',
    # 其他常见简称
    '供销社', '城投公司', '城投', '开发区', '工信局', '文化局',
    '邮政', '消防',
    # ★ 县四套班子（后缀表覆盖不了）
    '县政府', '政府',
    '县人大', '人大',
    # ★ 其他短单位
    '地方志',
    # 按需继续添加
}


def _is_unit(s):
    """判断一个字符串是单位名还是人名"""
    if not s or len(s) < 2:
        return False
    if s in _SHORT_UNIT_WHITELIST:
        return True
    if s in UNIT_ALIAS:              # ★ 别名也算单位
        return True
    for suffix in _UNIT_SUFFIXES:
        if s.endswith(suffix):
            return True
    if '通知参会' in s:
        return True
    if len(s) > 4:
        return True
    if s.startswith('各'):
        return True
    return False


def _split_mixed_items(s):
    if not s:
        return []
    s = s.replace('\n', '、')
    # 括号内容整体忽略，且必须在按顿号切分之前（避免括号内顿号截断单位名）
    s = re.sub(r'[（(][^（()）]*[)）]', '', s)
    parts = re.split(r'[、，,；;\s]+', s)
    items = []
    for p in parts:
        p = re.sub(r'[（(][^（()）]*$', '', p).strip()
        p = re.sub(r'^[^（()）]*[)）]', '', p).strip()
        p = re.sub(
            r'(主要负责同志参会|主要[及和]?分管负责同志|主要负责同志|主要参会|同志参会|参加|参会|出席|等)'
            r'[。.\s]*$', '', p
        ).strip(' 。.')
        if p and len(p) >= 2:
            items.append(p)
    return items


def _split_unit_names(s):
    if not s:
        return []
    s = s.replace('\n', '、')
    # 括号内容整体忽略（如「发改局（商务、工信、科技）」→「发改局」），
    # 必须在按顿号切分之前进行，否则括号内的顿号会把单位名截断
    s = re.sub(r'[（(][^（()）]*[)）]', '', s)
    parts = re.split(r'[、，,；;\s]+', s)
    units = []
    for p in parts:
        # 清理切分后残留的半个括号（极端情况）
        p = re.sub(r'[（(][^（()）]*$', '', p).strip()
        p = re.sub(r'^[^（()）]*[)）]', '', p).strip()
        p = re.sub(
            r'(主要负责同志参会|主要[及和]?分管负责同志|主要负责同志|主要参会|同志参会|参加|参会|出席|等)'
            r'[。.\s]*$', '', p
        ).strip(' 。.')
        if 2 <= len(p) <= 30:
            units.append(p)
    return units


def _split_person_names(s):
    if not s:
        return []
    s = s.replace('\n', '、')
    parts = re.split(r'[、，,；;\s]+', s)
    names = []
    for p in parts:
        p = re.sub(r'[（(].*?[)）]', '', p).strip()
        name = _strip_title_suffix(p)
        if 2 <= len(name) <= 4 and re.match(r'^[\u4e00-\u9fa5]+$', name):
            names.append(name)
    return names


def _strip_title_suffix(p):
    return re.sub(
        r'(局长|主任|处长|科长|股长|书记|部长|经理|总监|副总经理|总经理'
        r'|老师|同学|先生|女士|同志|领导'
        r'|副市长|市长|副县长|县长|副省长|省长|副厅长|厅长'
        r'|董事长|董事|理事长|秘书长'
        r'|常务副职|副书记|副职|主管|主要负责同志|主要负责人|主要)$',
        '', p
    ).strip()


# ==================== 统一入口 ====================
def parse_meeting(raw_content, use_ai=True):
    """
    统一解析入口
    返回: (result_dict, mode, model)
      result_dict = {title, time, location, leaders[], units[]}
      mode = 'ai' 或 'local'
      model = 实际使用的模型 ID（local 模式为 None）
    """
    local_result = parse_meeting_local(raw_content)

    if not use_ai:
        return local_result, 'local', None

    try:
        from utils.ai_helper import is_ai_available, extract_meeting_info_ai
    except Exception as e:
        print(f"⚠️ 加载 AI 模块失败: {e}")
        return local_result, 'local', None

    if not is_ai_available():
        print("ℹ️ AI 不可用（未配置 Key 或网络不通），使用本地规则")
        return local_result, 'local', None

    ai_result, model = extract_meeting_info_ai(raw_content)
    if not ai_result:
        print("⚠️ AI 模型池全部失败，回退本地规则")
        return local_result, 'local', None

    return _merge_results(local_result, ai_result, raw_content), 'ai', model


def _merge_results(local_r, ai_r, raw_content=''):
    """AI 优先，本地补充；units 合并后再做一次集合词展开 + 别名归并"""
    merged_leaders = _union(ai_r.get('leaders', []), local_r.get('leaders', []))
    merged_units   = _union(ai_r.get('units', []),   local_r.get('units', []))

    # ★ 双保险：如果 AI 把某单位错放到 leaders 里，从 leaders 里剔除
    cleaned_leaders = [x for x in merged_leaders if not _is_unit(x)]

    # ★ 三层兜底：裁尾去重 → 集合词展开 → 原文乡镇补全（防 AI 丢弃整条）
    final_units = ensure_town_coverage(
        expand_units(dedupe_units(merged_units)), raw_content)

    return {
        'title':    ai_r.get('title')    or local_r.get('title', ''),
        'time':     ai_r.get('time')     or local_r.get('time', ''),
        'location': ai_r.get('location') or local_r.get('location', ''),
        'leaders':  cleaned_leaders,
        'units':    final_units,
    }


def _union(a, b):
    result, seen = [], set()
    for x in list(a) + list(b):
        x = (x or '').strip()
        if x and x not in seen:
            seen.add(x)
            result.append(x)
    return result
