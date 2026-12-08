"""Bind worker capabilities to the admitted conversation without exposing them to the browser."""
import hashlib
import json
import re

from .iam_oauth import IAMFailure

SESSION = re.compile(r'(?:session-)?[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',re.I)
LEASE = 'megmeet:personal-cloud:lease:'
MARK = 'megmeet:task-network:v1:'

def session_id(value):
    return value if isinstance(value,str) and SESSION.fullmatch(value) else None

def request_session(path,query,body):
    if path.startswith('/__megmeet/tools/'):
        return session_id(body.get('session_id') if isinstance(body,dict) and 'session_id' in body else query.get('session_id'))
    if path.startswith('/api/'):
        if isinstance(body,dict):
            args=(body.get('payload') or {}).get('args') if isinstance(body.get('payload'),dict) else None
            if isinstance(args,dict):
                req=args.get('request')
                sid=session_id(req.get('sessionId')) if isinstance(req,dict) else None
                return sid or session_id(args.get('agentId'))
            return session_id(body.get('sessionId'))
        return session_id(query.get('sessionId'))
    return None

def marker(owner,sid):
    return MARK + owner + ':' + sid.lower().removeprefix('session-')

def order_message_key(owner,sid,request_id):
    if not isinstance(request_id,str) or not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}', request_id, re.I):
        return None
    return marker(owner,sid) + ':order-text:' + request_id.lower()


async def scope_for_request(redis,parent,owner,sid,selected,path,request_id=None,prompt=None):
    key=marker(owner,sid)+':'+hashlib.sha256(parent.encode()).hexdigest()
    names=set(selected)
    if path=='/__megmeet/tools/selection':
        # DSH expires the corresponding toolbar selection after 30 minutes.
        await redis.set(key+':selection',json.dumps(sorted(names)),ex=1800)
    elif path=='/api/session/prompt' or path.startswith('/__megmeet/tools/'):
        names.update(json.loads(await redis.get(key+':selection') or '[]'))
    if path == '/api/session/prompt' and 'sales-orders' in names and isinstance(prompt,dict):
        parts = prompt.get('content')
        cache_key = order_message_key(owner,sid,request_id)
        if cache_key and isinstance(parts,list) and any(isinstance(p,dict) and p.get('type') in ('file','image') for p in parts):
            fragments = []
            left = 2000
            for p in parts:
                if not isinstance(p,dict) or p.get('type') != 'text' or not isinstance(p.get('text'),str):
                    continue
                if left <= 0:
                    break
                part = p['text'][:left].strip()
                if part:
                    fragments.append(part)
                    left -= len(part) + 1
            if fragments:
                # 20 sequential attachment reads may outlive an hour. A retried request keeps its original wording.
                await redis.set(cache_key,'\n'.join(fragments),ex=4*3600,nx=True)
    return parent


SKILL_TAG = re.compile(r'(?<!\S)/([\w-]{1,180})(?!\S)')


def prompt_skill_names(request):
    """DSH's skill menu inserts '/name ' in text parts of the pending turn."""
    names = set()
    if not isinstance(request,dict) or not isinstance(request.get('content'),list):
        raise ValueError('invalid prompt content')
    for part in request.get('content', []):
        if isinstance(part, dict) and part.get('type') == 'text' and isinstance(part.get('text'), str):
            names.update(SKILL_TAG.findall(part['text']))
            if len(names) > 128:
                raise IAMFailure(400, 'too_many_skill_references')
    return names


def forbid_external_tools(actor):
    if actor.network_mode != 'public' or getattr(actor, 'task_network_mode', 'public') != 'public':
        raise IAMFailure(403, 'workspace_network_mode_invalid')


def check_model_destination(actor, base_url):
    # The model broker independently enforces its configured destinations and identity.
    forbid_external_tools(actor)
