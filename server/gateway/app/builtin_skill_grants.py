"""Built-in enterprise skills and their employee grant checks."""
from .history_store import _connect

PROJECT_NAMES = {'meeting': 'meeting-documents', 'infrastructure-monitor': 'infrastructure-monitor',
                 'sales-orders': 'sales-orders', 'sales-order-approval': 'sales-order-approval'}
BUNDLED = {'company-ppt-template': '公司演示文稿模板'}
# A colon is outside the uploadable package key alphabet. A packaged skill and
# a built-in with the same display name can therefore be assigned independently.
_RETIRED_NAMES = {'employee-cards', 'employee-badges', 'heatcost', 'drawing-cost-analysis', 'service',
                  'server-operations', 'logistics-query', 'patent-review', 'onboarding-health-review',
                  'enterprise-tools', 'dingtalk', 'megmeet-office'}
RETIRED_KEYS = frozenset(key for name in _RETIRED_NAMES for key in (name, 'builtin:' + name))
BUNDLED_GRANTS = {'builtin:' + skill: skill for skill in BUNDLED}


def _visible_bundled(cur, employee):
    from .plugin_admin import VERSION
    from .project_platform import SERVICE_USERS
    cur.execute("""SELECT plugin_key FROM platform.enterprise_plugin_grants
                   WHERE user_no=%s AND version=%s AND NOT enabled""", (employee,VERSION))
    denied = {r['plugin_key'] for r in cur.fetchall()}
    if employee not in SERVICE_USERS:
        denied.add('infrastructure-monitor')
    bundled = {skill for grant, skill in BUNDLED_GRANTS.items() if grant not in denied}
    return bundled | {name for key,name in PROJECT_NAMES.items() if key not in denied}


def bundled_skills_for_workspace(employee, network_mode):
    from .plugin_distribution import _principal
    from fastapi import HTTPException
    _principal(employee, 'web')
    if network_mode != 'public':
        raise HTTPException(403, 'workspace_network_mode_invalid')
    with _connect() as conn, conn.cursor() as cur:
        return sorted(_visible_bundled(cur, employee))
