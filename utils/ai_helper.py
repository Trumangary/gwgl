# -*- coding: utf-8 -*-
"""
AI 辅助工具：联网时调用大模型提取会议信息
无网络 / 无 Key / 调用失败  → 静默返回 None，由本地规则兜底
"""
import json
import socket
import ssl
import http.client
import time
from urllib.parse import urlparse

from config import (
    AI_ENABLED, AI_API_URL, AI_API_KEY, AI_MODEL,
    AI_TIMEOUT, AI_NETWORK_CHECK_TIMEOUT,
    ALL_TOWNS, ZONE_UNITS,
)
from utils import ai_models

# 网络状态缓存，避免高频探测
_network_cache = {'checked_at': 0, 'available': None}
_CACHE_TTL = 60  # 秒

# 单个地址的连接超时（秒）。该域名轮询解析出的多个 A 记录里常有不可达地址，
# 必须给每个地址一个短超时，才能在总预算内换下一个地址。
CONNECT_PER_ADDR = 3.0

# ===== 地址健康记忆 =====
# DNS 轮询应答中会混入不可达地址（实测如 8.153.154.229），且地址集合随时间变化。
# 记住最近一次连通的 IP 优先尝试；连续连不上的地址短期拉黑，避免每个请求
# 都在死地址上浪费 3 秒预算。
_addr_memo = {'good': None, 'bad': {}}  # bad: ip -> 拉黑截止时间戳
_BAD_TTL = 600  # 拉黑时长（秒）


def _ordered_addrs(infos):
    """把 getaddrinfo 结果排序：优先上次连通的地址，跳过拉黑期内的地址。
    若全部处于拉黑期则原样返回（仍逐个尝试，避免死锁）。"""
    now = time.time()
    alive, blacked = [], []
    for item in infos:
        ip = item[4][0]
        if _addr_memo['bad'].get(ip, 0) > now:
            blacked.append(item)
        elif ip == _addr_memo['good']:
            alive.insert(0, item)
        else:
            alive.append(item)
    return alive if alive else list(blacked) or list(infos)


def _open_conn(host, port, scheme, timeout):
    """按地址逐个尝试建立连接，返回已连通的 socket。

    先取 IPv4 地址列表（本机无 IPv6 出口，AAAA 记录只会白白耗时），
    按健康度排序（上次连通的优先、拉黑地址靠后），
    逐个以 CONNECT_PER_ADDR 秒连接，任一个成功即返回；
    总耗时不超过 timeout 秒。全部失败则抛出最后一个异常。
    """
    infos = _ordered_addrs(socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM))
    deadline = time.time() + max(timeout, 1)
    last_err = None
    for af, socktype, proto, _canon, sa in infos:
        left = deadline - time.time()
        if left <= 0.5:
            break
        sock = None
        try:
            sock = socket.socket(af, socktype, proto)
            sock.settimeout(min(CONNECT_PER_ADDR, left))
            sock.connect(sa)
            sock.settimeout(timeout)
            if scheme == 'https':
                ctx = ssl.create_default_context()
                sock = ctx.wrap_socket(sock, server_hostname=host)
            ip = sa[0]
            _addr_memo['good'] = ip
            _addr_memo['bad'].pop(ip, None)
            return sock
        except OSError as e:
            last_err = e
            _addr_memo['bad'][sa[0]] = time.time() + _BAD_TTL
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
    if last_err is not None:
        raise last_err
    raise OSError('no reachable address for %s' % host)


def check_network():
    """检查 AI 服务端点是否可达（带 60 秒缓存）

    原实现只连 DNS 返回的首个地址、超时 2 秒，一旦命中不可达地址就把
    「网络不通」写入缓存 60 秒，AI 被静默跳过。现改为逐地址尝试。
    """
    now = time.time()
    if (_network_cache['available'] is not None
            and now - _network_cache['checked_at'] < _CACHE_TTL):
        return _network_cache['available']

    available = False
    try:
        parsed = urlparse(AI_API_URL)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        if host:
            sock = _open_conn(host, port, parsed.scheme, AI_NETWORK_CHECK_TIMEOUT)
            sock.close()
            available = True
    except Exception:
        available = False

    _network_cache['available'] = available
    _network_cache['checked_at'] = time.time()
    return available


def is_ai_available():
    """综合判断 AI 是否可用"""
    if not AI_ENABLED:
        return False
    if not AI_API_URL or not AI_API_KEY:
        return False
    return check_network()


# ==================== 提示词 ====================
_PROMPT_HEAD = """你是一个专业的会议信息提取助手。请从用户提供的会议通知文本中，准确提取以下结构化信息。

严格按 JSON 格式返回：
{
  "title": "会议标题（原文若无明确标题，请根据内容概括）",
  "time": "会议时间，格式 YYYY-MM-DD HH:MM，无法精确到日则只填可识别部分",
  "location": "会议地点",
  "leaders": ["领导姓名1", "领导姓名2"],
  "units": ["参会单位1", "参会单位2"]
}

规则：
1. leaders 是参会/出席的【个人姓名】
2. units 是参会/出席的【单位、部门、科室、公司、委员会等名称】
3. 关键词参考（不限于）：
   - "参会领导""出席领导""参会人员""出席人员""参加人员""领导""参会人" 后面通常是姓名 → leaders
   - "参会单位""出席单位""参加单位""参会部门""单位""部门" 后面通常是单位名 → units
4. 姓名之间用顿号、逗号、空格、换行分隔都要识别
5. 忽略姓名后的职务后缀（如"张三局长"提取为"张三"）
6. 字段无法提取时：title/location/time 填空字符串，leaders/units 填空数组

【单位提取必须遵守的硬性规则】
7. 原文以顿号/逗号分隔的长串单位名录（即使没有"参会单位："这类引导词），也必须逐项拆开、逐条列入 units，不得合并成一整串。
8. 【集合词必须展开】出现"各镇""各乡镇""各镇街""各镇办"这类集合表述时，必须展开为具体乡镇并逐条列入 units，严禁原样输出"各镇"，也严禁整条丢弃：
   - 本县乡镇共 {n_town} 个：{towns}
   - 仅当原文出现带"区"的集合词（如"各镇区""各镇（区）"）时，额外追加：{zones}
   - 示例：原文"各镇服务中心主任" → units 依次列入 {towns}（共 {n_town} 条），职位后缀"服务中心主任"不跟入单位名
   - 示例：原文"各乡镇分管负责同志" → 同样展开为上述 {n_town} 个乡镇
9. 单位若带人员/职务后缀（如"××局分管负责同志""××公司经理""各镇服务中心主任"），提取时去掉后缀保留单位主体；但集合词必须先按第 8 条展开。
10. 不得因数量多而省略任何一项：原文列出的每个单位都要单独成条，宁多勿漏。
11. 【括号内容直接忽略】单位名后括号内的补充说明（如"发改局（商务、工信、科技）主要及分管负责同志""住建局（综合执法）"）一律去掉括号及其内容，只保留单位主体："发改局""住建局"。严禁把括号片段（如"商务""科技）主要及"）单独当作单位输出。
12. 【内部科室不单独成条】"××局相关科室负责人""××局各科室""××局内设股室"这类表述指的是该单位内部科室，不是独立参会单位，一律不输出；该单位本身若已列出则不重复，若未列出则只输出单位主体（如"发改局"）。

只输出 JSON，不要任何解释、不要 markdown 代码块标记。"""

# 乡镇清单从 config 注入，避免与部署环境脱节
# 注意：prompt 内含 JSON 示例的花括号，不能用 str.format，改用占位替换
MEETING_EXTRACT_PROMPT = (
    _PROMPT_HEAD
    .replace('{n_town}', str(len(ALL_TOWNS)))
    .replace('{towns}', '、'.join(ALL_TOWNS))
    .replace('{zones}', '、'.join(ZONE_UNITS))
)


# ==================== 调用与规范化 ====================
def _request_json(method, url, payload=None, timeout=10):
    """通用 JSON 请求：复用 _open_conn 的逐地址短超时策略。

    返回 (status, body_bytes)。payload 为 dict 时以 JSON 发送。
    """
    parsed = urlparse(url)
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    path = parsed.path or '/'
    if parsed.query:
        path += '?' + parsed.query

    body = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    sock = _open_conn(host, port, parsed.scheme, timeout)
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.sock = sock
        headers = {'Authorization': 'Bearer ' + AI_API_KEY}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _get_json(url, timeout=10):
    """GET 请求，返回 (status, body_bytes)。供模型池拉取 /v1/models 使用。"""
    return _request_json('GET', url, None, timeout)


def _post_json(payload, timeout):
    """发送 POST 请求，返回 (status, body_bytes)。"""
    return _request_json('POST', AI_API_URL, payload, timeout)


def _strip_think(content):
    """剥离推理型模型输出中的 <think>...</think> 思考链。"""
    if '<think>' in content:
        # 思考链可能在答案前或包裹答案，逐段剥离
        while '<think>' in content:
            start = content.find('<think>')
            end = content.find('</think>', start)
            if end == -1:
                content = content[:start]
                break
            content = content[:start] + content[end + len('</think>'):]
        content = content.strip()
    return content


def extract_meeting_info_ai(raw_content):
    """遍历模型池择优调用，失败自动切换下一个模型。

    返回 (result, model)：成功时为 (规范化结果, 实际使用的模型 ID)，
    全部失败返回 (None, None)，由本地规则兜底。
    """
    if not is_ai_available():
        return None, None

    pool = ai_models.candidates()
    if not pool:
        return None, None

    # 最多尝试 3 个模型，避免整段请求拖太久
    for m in pool[:3]:
        model = m['id']
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": MEETING_EXTRACT_PROMPT},
                {"role": "user", "content": raw_content},
            ],
            "temperature": 0.1,
            "stream": False,
        }
        t0 = time.time()
        try:
            status, data = _post_json(payload, AI_TIMEOUT)
            ms = int((time.time() - t0) * 1000)
            err_text = data[:300].decode('utf-8', 'ignore')

            if status in (401, 403):
                # 鉴权失败与模型无关，整个池都调不动，直接终止
                print(f"⚠️ AI 鉴权失败 HTTP {status}: {err_text}")
                _network_cache['available'] = False
                _network_cache['checked_at'] = time.time()
                return None, None
            if status >= 400:
                print(f"⚠️ [{model}] HTTP {status}: {err_text}")
                ai_models.record(model, False, ms, f'HTTP {status}: {err_text[:120]}')
                continue

            body = json.loads(data.decode('utf-8'))
            content = body['choices'][0]['message']['content'].strip()
            content = _strip_think(content)

            # 去掉可能被模型包裹的 ```json ``` 或 "json" 前缀
            if content.startswith('```'):
                content = content.split('\n', 1)[1] if '\n' in content else content[3:]
                if content.rstrip().endswith('```'):
                    content = content.rstrip()[:-3]
            content = content.strip()
            if content.lower().startswith('json'):
                content = content[4:].lstrip()

            result = json.loads(content)
            if not isinstance(result, dict):
                print(f"⚠️ [{model}] 返回的不是 JSON 对象: {str(result)[:120]}")
                ai_models.record(model, False, ms, '返回非 JSON 对象')
                continue

            ai_models.record(model, True, ms)
            return _normalize_result(result), model

        except Exception as e:
            ms = int((time.time() - t0) * 1000)
            print(f"⚠️ [{model}] 提取失败，尝试下一个模型: {e}")
            ai_models.record(model, False, ms, str(e))
            continue

    return None, None


def _normalize_result(data):
    """规范化 AI 返回结构"""
    if not isinstance(data, dict):
        return None
    return {
        'title':    str(data.get('title') or '').strip(),
        'time':     str(data.get('time') or '').strip(),
        'location': str(data.get('location') or '').strip(),
        'leaders':  _clean_str_list(data.get('leaders')),
        'units':    _clean_str_list(data.get('units')),
    }


def _clean_str_list(lst):
    """把可能混入 dict / 空值的列表清洗成纯字符串列表"""
    if not isinstance(lst, list):
        return []
    result = []
    for x in lst:
        if isinstance(x, str):
            x = x.strip()
        elif isinstance(x, dict):
            x = str(x.get('name') or '').strip()
        else:
            continue
        if x:
            result.append(x)
    return result