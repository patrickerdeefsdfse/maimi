"""Resolve and page effective plugin administrators under the gateway's IAM owner."""
from fastapi import HTTPException

EVENT_SCOPE = ("actor=%s AND action='plugin_admin_role' AND plugin_key='role:plugin-admin' "
               "AND version='*' AND client IS NULL")


def effective(employee, event, owner, initial):
    if owner is not None and employee == owner:
        return {'employee': employee, 'role':'owner', 'revision':0}
    if event and event['status'] not in ('granted', 'revoked'):
        raise HTTPException(503, 'plugin_admin_role_unavailable')
    granted = event['status'] == 'granted' if event else employee in initial
    return {'employee': employee, 'role':'manager' if granted else 'reader',
            'revision':event['id'] if event else 0}


def page(cur, owner, initial, after, limit):
    # Every no-event candidate is an initial manager or owner. Test for revocation
    # after selecting the newest owner-authored event, including for initial roles.
    defaults = sorted(set(initial) | ({owner} if owner else set()))
    cur.execute(f"""WITH latest AS (
        SELECT DISTINCT ON (employee) employee,id,status FROM platform.plugin_release_events
        WHERE {EVENT_SCOPE} AND employee > %s AND employee ~ '^M[0-9]{{8}}$'
        ORDER BY employee,id DESC
    ), candidates AS (
        SELECT employee FROM latest UNION SELECT unnest(%s::text[])
    )
    SELECT c.employee,l.id,l.status FROM candidates c LEFT JOIN latest l USING(employee)
    WHERE c.employee > %s AND (c.employee=%s OR l.status IS DISTINCT FROM 'revoked')
    ORDER BY c.employee LIMIT %s""", (owner, after, defaults, after, owner, limit+1))
    rows = cur.fetchall()
    items = []
    for record in rows[:limit]:
        item = effective(record['employee'], record if record['id'] is not None else None, owner, initial)
        item['source'] = 'owner' if item['role']=='owner' else 'assigned' if item['revision'] else 'initial'
        items.append(item)
    return {'items':items, 'next_after':items[-1]['employee'] if len(rows)>limit else None}

