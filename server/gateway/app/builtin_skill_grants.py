"""Built-in enterprise skills and their employee grant checks."""
from .history_store import _connect

PROJECT_NAMES = {'meeting': 'meeting-documents', 'infrastructure-monitor': 'infrastructure-monitor',
                 'sales-orders': 'sales-orders', 'sales-order-approval': 'sales-order-approval'}
EXPLICIT_PROJECTS = frozenset({'sales-orders', 'sales-order-approval'})
# Keep the existing registry/runner identifiers for persisted grants. Each EW
# capability needs its own explicit grant, including write preparation.
READONLY_CONNECTORS = {
    'material-selection': '电子元器件物料选型',
    'material-alternatives': '替代料分析',
    'datasheet-assistant': '规格书助手',
    'bom-draft': 'BOM 智能制作（草稿）',
    'bom-optimization': 'BOM 优化分析',
    'enterprise-knowledge': '企业知识库检索',
    'knowledge-authoring': '知识库建设助手（本人确认）',
    'ew-case-search': '企业案例查询',
    'component-compare': '产品参数对比',
    'technical-research': '技术资料助手',
}
READONLY_GRANTS = {'builtin:' + key: key for key in READONLY_CONNECTORS}
READONLY_RUNNER = 'maimi-readonly-connector'
BUNDLED = {'company-ppt-template': '公司演示文稿模板'}
# A colon is outside the uploadable package key alphabet. A packaged skill and
# a built-in with the same display name can therefore be assigned independently.
_RETIRED_NAMES = {'employee-cards', 'employee-badges', 'heatcost', 'drawing-cost-analysis', 'service',
                  'server-operations', 'logistics-query', 'patent-review', 'onboarding-health-review',
                  'enterprise-tools', 'dingtalk', 'megmeet-office'}
RETIRED_KEYS = frozenset(key for name in _RETIRED_NAMES for key in (name, 'builtin:' + name))
BUNDLED_GRANTS = {'builtin:' + skill: skill for skill in BUNDLED}


def _granted_readonly_connectors(cur, employee):
    from .plugin_admin import VERSION
    cur.execute("""SELECT g.plugin_key FROM platform.enterprise_plugin_grants g
        JOIN platform.enterprise_plugin_catalog p USING (plugin_key,version)
        WHERE g.user_no=%s AND g.version=%s AND g.enabled AND p.enabled
          AND p.runner=%s AND g.plugin_key=ANY(%s)""",
        (employee, VERSION, READONLY_RUNNER, list(READONLY_GRANTS)))
    return {READONLY_GRANTS[row['plugin_key']] for row in cur.fetchall()}


def granted_readonly_connectors(employee):
    with _connect() as conn, conn.cursor() as cur:
        return _granted_readonly_connectors(cur, employee)


def visible_projects(cur, employee):
    """Resolve project grants once per transaction, including the two opt-in skills."""
    from .plugin_admin import VERSION
    from .project_platform import SERVICE_USERS
    cur.execute("""SELECT g.plugin_key, g.enabled AND p.enabled AS enabled
                   FROM platform.enterprise_plugin_grants g
                   JOIN platform.enterprise_plugin_catalog p USING (plugin_key,version)
                   WHERE g.user_no=%s AND g.version=%s AND g.plugin_key=ANY(%s)""",
                (employee, VERSION, sorted(PROJECT_NAMES)))
    decisions = {r['plugin_key']: r['enabled'] for r in cur.fetchall()}
    return {key for key in PROJECT_NAMES
            if decisions.get(key, key not in EXPLICIT_PROJECTS)
            and (key != 'infrastructure-monitor' or employee in SERVICE_USERS)}


def _visible_bundled(cur, employee):
    from .plugin_admin import VERSION
    cur.execute("""SELECT plugin_key FROM platform.enterprise_plugin_grants
                   WHERE user_no=%s AND version=%s AND NOT enabled""", (employee,VERSION))
    denied = {r['plugin_key'] for r in cur.fetchall()}
    bundled = {skill for grant, skill in BUNDLED_GRANTS.items() if grant not in denied}
    return bundled | _granted_readonly_connectors(cur, employee) | {PROJECT_NAMES[key] for key in visible_projects(cur, employee)}


def bundled_skills_for_workspace(employee, network_mode):
    from .plugin_distribution import _principal
    from fastapi import HTTPException
    _principal(employee, 'web')
    if network_mode != 'public':
        raise HTTPException(403, 'workspace_network_mode_invalid')
    with _connect() as conn, conn.cursor() as cur:
        return sorted(_visible_bundled(cur, employee))
