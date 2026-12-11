"""Public operational labels. Collector text never supplies a diagnostic description."""
from .production_monitor import MESSAGES as SYSTEM_MESSAGES


GUIDES = {
    'EW_HEALTH_UNAVAILABLE': (
        '企业技能的上游健康接口未正常响应',
        '根据对象核对物料或知识库服务，从网关检查配置地址、允许的端口和上游运行状态。'),
    'BACKUP_FAILURE_DOMAIN_SHARED': (
        '备份与业务仍共用故障域',
        '核对该节点最近一次备份的存放位置和独立副本的恢复记录。'),
    'NAS_BACKUP_UNKNOWN': (
        '共享存储的独立备份尚未核实',
        '向存储管理员核对备份范围、最近成功时间和恢复演练回执。'),
    'HARD_FAILURE_RECOVERY_NOT_ACCEPTED': (
        '集群断电或网络分区后的业务接续尚未验收',
        '查看最近的故障切换演练记录，确认应用与数据恢复结果。'),
    'SECONDARY_SEARCH_EGRESS_UNREACHABLE': (
        '备用搜索的 HTTPS 出口探测失败',
        '核对该主机最近一次备用搜索探测和出口策略；此项仅反映备用搜索。'),
    'REDIS_MEMORY_UNAVAILABLE': (
        'Redis 内存采样暂不可用', '检查该节点采集器的连接状态与采样时间。'),
    'REDIS_MEMORY_HIGH': (
        'Redis 内存使用达到预警线', '查看内存限额与占用趋势，核对会话缓存增长情况。'),
    'REDIS_MEMORY_CRITICAL': (
        'Redis 内存使用达到严重告警线', '检查内存余量、淘汰计数和近期缓存增长。'),
}
ALERT_TITLES = {**SYSTEM_MESSAGES, **{key: guide[0] for key, guide in GUIDES.items()}}


def enrich_snapshot(alerts):
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        alert.pop('catalog_title', None)
        alert.pop('suggested_action', None)
        code = alert.get('code')
        if isinstance(code, str) and code in ALERT_TITLES:
            alert['catalog_title'] = ALERT_TITLES[code]
            if code in GUIDES:
                alert['suggested_action'] = GUIDES[code][1]

