"""Bounded metadata at the operation boundary. Never inspect request bodies, routes or exceptions."""
import hashlib
import os
import threading
import time
from collections import Counter

MESSAGES = {
    'HTTP_SERVER_ERROR': '网关请求返回服务器错误',
    'HTTP_LIMITED': '网关请求触发限流',
    'SERVICE_ERROR': '订单接口调用失败',
    'SERVICE_OK': '订单接口调用完成',
    'SKILL_ORDER_CALL': '销售订单工具调用',
    'SKILL_APPROVAL_CALL': '销售订单审核工具调用',
    'READY': '工作区已可用',
    'RELEASED': '工作区已释放',
    'UNCERTAIN': '运行状态待核实',
    'STOPPING': '工作区正在停止',
    'PG_ACTIVE_SLOW': '采样时有执行超过 2 秒的查询',
    'BACKUP_OK': '备份任务成功',
    'BACKUP_FAILED': '最近备份任务失败',
    'RESTORE_VERIFIED': '备份恢复校验通过',
    'ALERT_OPENED': '发现告警',
    'ALERT_ACKNOWLEDGED': '管理员已确认告警',
    'ALERT_RESOLVED': '告警恢复',
}
GATEWAY_SOURCES = ('gateway','sales-orders','material-selection','enterprise-knowledge')
SOURCES = ('gateway','personal-cloud-manager','execution-manager',*GATEWAY_SOURCES[1:],'postgres','backup','monitor')
SECTIONS = {**dict.fromkeys(GATEWAY_SOURCES,'service'),'personal-cloud-manager':'service','execution-manager':'service',
            'postgres':'database','backup':'backup','monitor':'alert'}
_lock = threading.Lock()
_recent = Counter()
_replica = 'replica-' + hashlib.sha256(os.urandom(16)).hexdigest()[:10]
_OUTCOMES = {
    ('gateway','HTTP_SERVER_ERROR'):'ERROR', ('gateway','HTTP_LIMITED'):'WARN',
    ('sales-orders','SERVICE_ERROR'):'ERROR', ('sales-orders','SERVICE_OK'):'INFO',
    ('sales-orders','SKILL_ORDER_CALL'):'INFO', ('sales-orders','SKILL_APPROVAL_CALL'):'INFO',
}

def record(source, code):
    if (source,code) not in _OUTCOMES:
        return
    now = int(time.time()) // 60 * 60
    with _lock:
        _recent[(now,source,code)] += 1
        if len(_recent) > 64:
            for key in list(_recent):
                if key[0] < now-600:
                    del _recent[key]

def pending(now):
    with _lock:
        for key in list(_recent):
            if key[0] < now-600:
                del _recent[key]
        return [(at,source,_replica,_OUTCOMES[source,code],
                 code,min(n,2147483647)) for (at,source,code),n in _recent.items()]

class GatewayOutcomes:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        started = False
        async def report(message):
            nonlocal started
            if message['type'] == 'http.response.start':
                started = True
                status = message['status']
                if status >= 500:
                    record('gateway','HTTP_SERVER_ERROR')
                elif status == 429:
                    record('gateway','HTTP_LIMITED')
            await send(message)
        try:
            await self.app(scope, receive, report)
        except Exception:
            if not started:
                record('gateway','HTTP_SERVER_ERROR')
            raise

