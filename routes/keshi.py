# -*- coding: utf-8 -*-
"""来文登记路由（综合二科）"""
from datetime import date, datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify

from utils import keshi
from utils.logger import log_operation

keshi_bp = Blueprint('keshi', __name__, url_prefix='/keshi')


def _ip():
    return request.headers.get('X-Forwarded-For', request.remote_addr or '').split(',')[0].strip()


@keshi_bp.route('/')
def index():
    state = request.args.get('state', keshi.STATE_TODO)
    if state in ('', 'all', '全部'):
        state = ''
    kw = (request.args.get('kw') or '').strip()
    d1 = (request.args.get('d1') or '').strip()
    d2 = (request.args.get('d2') or '').strip()

    rows = keshi.list_records(state=state, kw=kw, d1=d1, d2=d2)
    no_wenhao = sum(1 for r in rows if not (r.get('wenhao') or '').strip())
    cfg = keshi.get_settings()
    return render_template(
        'keshi.html',
        rows=rows,
        no_wenhao=no_wenhao,
        stats=keshi.stats(),
        cfg=cfg,
        state=state or 'all',
        kw=kw, d1=d1, d2=d2,
        now=datetime.now().strftime('%Y-%m-%dT%H:%M'),
        today=date.today().isoformat(),
    )


@keshi_bp.route('/add', methods=['POST'])
def add():
    rid, err = keshi.create(request.form)
    if err:
        flash(err, 'error')
    else:
        rec = keshi.get_record(rid) or {}
        log_operation('新增', rid, '来文登记：%s' % (rec.get('wenhao') or rec.get('file_content') or ''),
                      '送达 %s，时限 %s 天，到期 %s' % (rec.get('songda_shijian', ''),
                                                rec.get('xianshi_tianshu', ''),
                                                rec.get('daoqi_riqi', '')), _ip())
        flash('已登记，到期日 %s' % rec.get('daoqi_riqi', ''), 'ok')
        _flash_wenhao_dup(rec.get('wenhao'), rid)
    return redirect(url_for('keshi.index', **_keep_state()))


@keshi_bp.route('/add_ajax', methods=['POST'])
def add_ajax():
    """底部新增栏（JSON）：与签批台账底部栏一致的录入方式。"""
    data = request.get_json(silent=True) or {}
    rid, err = keshi.create(data)
    if err:
        return jsonify({'ok': False, 'err': err})
    rec = keshi.get_record(rid) or {}
    log_operation('新增', rid, '来文登记：%s' % (rec.get('wenhao') or rec.get('file_content') or ''),
                  '送达 %s，时限 %s 天，到期 %s' % (rec.get('songda_shijian', ''),
                                            rec.get('xianshi_tianshu', ''),
                                            rec.get('daoqi_riqi', '')), _ip())
    usage = keshi.wenhao_usage(rec.get('wenhao'), exclude_id=rid)
    return jsonify({'ok': True, 'id': rid, 'daoqi_riqi': rec.get('daoqi_riqi', ''),
                    'dup_count': usage['count'], 'last_songda': usage['last_songda']})


@keshi_bp.route('/<int:rid>/edit', methods=['POST'])
def edit(rid):
    ok, err = keshi.update(rid, request.form)
    if ok:
        log_operation('编辑', rid, '来文登记：%s' % (request.form.get('wenhao') or request.form.get('file_content') or ''), '', _ip())
        flash('已保存', 'ok')
        _flash_wenhao_dup(request.form.get('wenhao'), rid)
    else:
        flash(err, 'error')
    return redirect(url_for('keshi.index', **_keep_state()))


def _flash_wenhao_dup(wenhao, exclude_id=None):
    """同文号已有其他记录时给出黄色提醒，不阻断保存。"""
    usage = keshi.wenhao_usage(wenhao, exclude_id=exclude_id)
    if usage['count'] > 0:
        last = usage['last_songda']
        tail = '，最近送达 %s' % last if last else ''
        flash('提示：文号 %s 已登记 %d 条记录%s，请注意区分。'
              % (wenhao, usage['count'], tail), 'warn')


@keshi_bp.route('/wenhao_count')
def wenhao_count():
    """前端实时查重：同文号已登记条数（可排除自身 id）。"""
    wenhao = (request.args.get('wenhao') or '').strip()
    exclude = request.args.get('exclude', type=int)
    return jsonify(keshi.wenhao_usage(wenhao, exclude_id=exclude))


@keshi_bp.route('/<int:rid>/send', methods=['POST'])
def send(rid):
    when, err = keshi.mark_sent(rid, request.form.get('songqian_shijian'))
    if err:
        flash(err, 'error')
        return redirect(url_for('keshi.index', **_keep_state()))
    log_operation('送签', rid, '来文登记送签', '送签时间 %s' % when, _ip())
    flash('已送签（%s），计时停止' % when, 'ok')
    return redirect(url_for('keshi.index', **_keep_state()))


@keshi_bp.route('/<int:rid>/pishi', methods=['POST'])
def to_pishi(rid):
    info, err = keshi.mark_pishi(rid, request.form.get('lingdao_pishi'),
                                 request.form.get('pishi_date'))
    if err:
        flash(err, 'error')
    else:
        xu = info['xuhao_label']
        target = info['label']
        if info.get('sign_type') == 'electronic':
            # 电子签批台账不设序号
            if info['created']:
                msg = '已在%s台账新建记录' % target
            else:
                msg = '该文号已在%s台账存在，已关联，未重复新建' % target
        else:
            if info['created']:
                msg = '已在%s台账新建记录（第 %s 号）' % (target, xu)
            else:
                msg = '文号已在%s台账存在，已关联（第 %s 号），未重复新建' % (target, xu)
        if info.get('filled'):
            msg += '，并回填批示内容'
        log_operation('转签批', rid, '来文登记转签批',
                      ('新建%s #%s' if info['created'] else '关联%s #%s') % (target, xu)
                      if info.get('sign_type') != 'electronic'
                      else (('新建%s' if info['created'] else '关联%s') % target), _ip())
        flash(msg, 'ok')
    return redirect(url_for('keshi.index', **_keep_state()))


@keshi_bp.route('/<int:rid>/delete', methods=['POST'])
def delete(rid):
    ok, err = keshi.remove(rid)
    if ok:
        log_operation('删除', rid, '来文登记删除', '', _ip())
        flash('已删除', 'ok')
    else:
        flash(err, 'error')
    return redirect(url_for('keshi.index', **_keep_state()))


@keshi_bp.route('/settings', methods=['GET', 'POST'])
def settings():
    if request.method == 'GET':
        # 该地址仅供表单提交，直接访问时回到列表，避免 405 页面
        flash('期限设置在列表页右上角「期限设置」中修改', 'ok')
        return redirect(url_for('keshi.index'))
    cfg = keshi.save_settings(request.form.get('days'), request.form.get('lead'),
                              request.form.get('mode'), request.form.get('holidays'))
    log_operation('编辑', None, '来文登记期限设置',
                  '时限 %s 天 / 预警提前 %s 天 / %s' % (cfg['days'], cfg['lead'], cfg['mode']), _ip())
    flash('期限设置已保存', 'ok')
    return redirect(url_for('keshi.index', **_keep_state()))


def _keep_state():
    st = request.form.get('back_state') or request.args.get('state') or ''
    return {'state': st} if st else {}
