"""Construct the retained session bridge used by older browser tabs."""
import hashlib

SESSION_SHA256 = '5c50c61d50d773403ace6af85d42ee902e50fb0bafee93fca7d115e88dff0431'


BINDING_SCRIPT = r'''
// r90: only our byte-pinned company module calls this adapter with its own ctx.
(function installNativeConnectionBinding(target) {
  'use strict';
  if (target.__MEGMEET_ATTACH_CONNECTION_R90__) return;
  const attached = new WeakSet();
  target.__MEGMEET_ATTACH_CONNECTION_R90__ = function attach(ctx) {
    const recovery = target.__MEGMEET_CLOUD_RECOVERY__;
    if (!recovery || !ctx || typeof ctx.inject !== 'function') {
      recovery?.adapterUnavailable(); return;
    }
    if (attached.has(ctx)) return;
    attached.add(ctx);
    ctx.inject(['connection'], scoped => {
      const connection = scoped.get('connection');
      if (!connection || typeof connection.state?.getSnapshot !== 'function'
          || typeof connection.state?.subscribe !== 'function'
          || typeof connection.reconnect !== 'function') {
        recovery.adapterUnavailable(); return;
      }
      const release = recovery.attachNative({
        getState: () => connection.state.getSnapshot(),
        subscribe: listener => connection.state.subscribe(listener),
        reconnect: () => connection.reconnect(),
        // No page reload is authorized by this adapter, even for an idle page.
        canRefresh: () => false,
      });
      scoped.on('dispose', () => { release(); recovery.adapterUnavailable(); });
    });
  };
})(globalThis);
'''


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise RuntimeError('R90_SESSION_ANCHOR_CHANGED')
    return text.replace(old, new, 1)


def adapt_session_script(original):
    if hashlib.sha256(original.encode('utf8')).hexdigest() != SESSION_SHA256:
        raise RuntimeError('R90_SESSION_SOURCE_CHANGED')
    start = original.index('    function maybeRefresh() {')
    end = original.index("    async function recover(reason='manual') {", start)
    text = original[:start] + '''    function maybeRefresh() {
      refreshTimer=null;
      if(!active())return;
      if(!hooks){publish({status:'transport_unavailable'});return;}
      if(hooks.getState()==='connected'){publish({status:'ready'});return;}
      // The native loop owns transport retry. Never infer disposable drafts or reload.
      publish({status:'refresh_waiting'});
    }
''' + original[end:]
    text = replace_once(text,
        "            // Never replay the failed business request. Only replace transport.\n            queueRequest=null;queueDeadline=0;\n            hooks?.reconnect();",
        """            queueRequest=null;queueDeadline=0;
            // Host readiness is separate from the native event generation.
            if(!hooks){publish({status:'transport_unavailable'});return false;}
            if(hooks.getState()==='connected'){publish({status:'ready'});void presence();return true;}
            // Never replay the failed business request. Only replace transport.
            hooks.reconnect();""")
    text = replace_once(text, "      if(state.status==='recovering')hooks.reconnect();\n", '')
    text = replace_once(text, '      hasNative:()=>!!hooks,',
        "      hasNative:()=>!!hooks,\n      adapterUnavailable:()=>{if(active()&&!hooks)publish({status:'transport_unavailable'});},")
    text = replace_once(text,
        "      refresh_waiting:'连接仍未恢复。请先处理当前草稿、附件或任务，再刷新页面。',",
        "      refresh_waiting:'连接暂未恢复。当前输入已保留，可重新连接。',\n      transport_unavailable:'页面连接组件尚未就绪。当前输入已保留，请稍后重新连接。',")
    text = replace_once(text,
        "    }else if(['recovery_failed','refresh_waiting','idle_released','queue_expired','queue_cancelled','queue_cancel_unconfirmed'].includes(snapshot.status)){",
        "    }else if(['recovery_failed','refresh_waiting','transport_unavailable','idle_released','queue_expired','queue_cancelled','queue_cancel_unconfirmed'].includes(snapshot.status)){")
    if 'options.refresh()' in text:
        raise RuntimeError('R90_AUTOMATIC_REFRESH_REMAINS')
    return text + BINDING_SCRIPT
