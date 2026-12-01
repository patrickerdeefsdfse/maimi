"""Upgrade the exact earlier company web module to the current sales editor. Generated from client.template.js."""
import hashlib

INPUT_SIZE = 1832526
INPUT_SHA = '223922ac4abcc6d3b3ae405f62b68ac2347902bd539aed9b8f8e586654ba004d'
OUTPUT_SHA = '94e261f8b5a10cc4e49d70c415860e89fa102d7ceb96bbf9a62b864eeb27c28a'
PATCH = (
    (1816198, 1816198, "    const canConfirm=actions.some(a=>a?.kind==='invoke'&&a.connector==='sales-orders'&&a.action==='confirm_order'&&a.arguments?.order_id===id&&a.arguments.revision===revision)\n      || (initialReview&&!submit);\n    const confirmOrder=()=>invoke('confirm_order',{order_id:id,revision,...(dirty?{changes:buildChanges()}:{})});\n"),
    (1816753, 1816753, "      editor.submission_error?h('p',{role:'alert',style:{color:'#883728'}},text(editor.submission_error,1000)):null,\n"),
    (1819280, 1819351, "        !readOnly&&canConfirm?btn(dirty?'保存更改并建单':'确认建单',confirmOrder,inactive,true):null,\n        !readOnly&&!canConfirm?btn('保存更正',save,inactive||!dirty,true):null,\n"),
    (1819505, 1819661, "        !readOnly&&!canConfirm&&prepare?btn('预览订单',()=>invoke('prepare',prepare.arguments),inactive||dirty):null,\n"),
    (1821400, 1821497, "      return !(editorIds.has(a?.arguments?.order_id)&&['prepare','submit','confirm_order'].includes(a?.action));\n"),
)

def _previous_order_client(data):
    if len(data) != INPUT_SIZE or hashlib.sha256(data).hexdigest() != INPUT_SHA:
        return data
    for start,end,text in reversed(PATCH):
        data = data[:start] + text.encode() + data[end:]
    if hashlib.sha256(data).hexdigest() != OUTPUT_SHA:
        raise ValueError("Order UI digest mismatch")
    return data

CUSTOMER_PATCH = (
    (1810104, 1810104, '    const [freeCompany,setFreeCompany]=useState(false);\n'),
    (1810149, 1810149, "    const companies=Array.isArray(editor.business_entities)?editor.business_entities:[];\n    const customers=Array.isArray(editor.customer_candidates)?editor.customer_candidates:[];\n    const customerReview=Array.isArray(editor.customer_candidates)||Array.isArray(editor.business_entities);\n    const customerChanged=customerReview&&['header.customer_name','header.account_number'].some(key=>own(changes,key));\n    const setCustomer=(name,account)=>{\n      setChanges(old=>{\n        const edited={...old};\n        for(const [field,value] of [['customer_name',name],['account_number',account]]){\n          const key='header.'+field;\n          if(value===plain(header[field]))delete edited[key];else edited[key]=value;\n        }\n        return edited;\n      });\n      setNotice('');\n    };\n"),
    (1812050, 1812155, "      const recheck=customerChanged&&row&&['item_code','unit_price'].includes(field);\n      const flag=recheck?'待核':modified?'已修改':(absent&&(required||issue.some(x=>x.code==='required')))?'待补':\n"),
    (1812465, 1812650, "      const description=[recheck?'更换客户后将重新核对料号和价格。':'',modified?'保存前：'+(base||'空'):'',rule?((rule.previous!=null?'原值：'+plain(rule.previous)+'。':'')+plain(rule.reason||'按业务规则填入')):'',\n"),
    (1813131, 1813670, "      const input=(extra={})=>h('input',{...props,type:'text',inputMode:numericFields.has(field)?'decimal':undefined,maxLength:500,autoComplete:'off',spellCheck:false,\n        placeholder:['request_date','order_date'].includes(field)?'YYYY-MM-DD':undefined,...extra});\n      const customCompany='__maimi_sales_custom__';\n      const companyOptions=companies.includes(value)||!value?companies:[value,...companies];\n      let controlNode=basisFields.has(field)?h('select',props,...[['','未填写'],['inclusive','含税'],['exclusive','未税'],['unknown','待确认']].map(([v,l])=>h('option',{key:v,value:v},l))):\n        input();\n      if(field==='business_entity'&&companies.length){\n        controlNode=h(React.Fragment,null,\n          h('select',{...props,value:freeCompany?customCompany:value,onChange:e=>{\n            const custom=e.target.value===customCompany;\n            setFreeCompany(custom);\n            if(!custom)bind(local,e.target.value,base);\n          }},h('option',{value:''},'请选择销售公司'),...companyOptions.map(v=>h('option',{key:v,value:v},v)),\n            h('option',{value:customCompany},'手动填写')),\n          freeCompany?input({'aria-label':'手动填写销售公司'}):null);\n      }else if(field==='customer_name'&&customerReview){\n        const account=own(changes,'header.account_number')?changes['header.account_number']:plain(header.account_number);\n        const matched=customers.findIndex(c=>c.party_name===value&&c.account_number===account);\n        controlNode=h('div',{style:{display:'flex',alignItems:'stretch',minWidth:0,gap:4}},\n          input({onChange:e=>setCustomer(e.target.value,e.target.value===plain(header.customer_name)?plain(header.account_number):'')}),\n          customers.length?h('select',{'aria-label':'选择客户候选',title:'选择客户名称及账号',disabled:inactive,value:'',\n            style:{...control,width:64,flex:'0 0 64px',padding:'3px 2px',cursor:inactive?'default':'pointer'},\n            onChange:e=>{const idx=Number(e.target.value);if(e.target.value!==''&&customers[idx])setCustomer(customers[idx].party_name,customers[idx].account_number);}},\n            h('option',{value:''},'候选'),...customers.map((c,i)=>h('option',{key:i,value:String(i)},(i===matched?'✓ ':'')+c.party_name+' · '+c.account_number))):null);\n      }\n      return h('div',{key:field,style:{display:'grid',gap:4,minWidth:0,alignContent:'start'}},\n"),
    (1819722, 1819835, "        !readOnly&&canConfirm?btn(customerChanged?'更新客户并重新核对':dirty?'保存更改并建单':'确认建单',customerChanged?save:confirmOrder,inactive,true):null,\n"),
)

def _customer_review_client(data):
    data = _previous_order_client(data)
    if len(data) != 1833076 or hashlib.sha256(data).hexdigest() != '94e261f8b5a10cc4e49d70c415860e89fa102d7ceb96bbf9a62b864eeb27c28a':
        return data
    for start, end, text in reversed(CUSTOMER_PATCH):
        data = data[:start] + text.encode() + data[end:]
    if hashlib.sha256(data).hexdigest() != 'd377a6ed5976995ccd08bf2298ffc7bd67f4a1a60522bbeed8563decc864d14b':
        raise ValueError("Customer review asset mismatch")
    return data


ORDER_LINE_LABELS = [("      h('details',null,h('summary',{style:{cursor:'pointer'}},'其他订单字段')", "      editor.ship_org_code?h('small',{style:tone},own(changes,'header.business_entity')?'更改销售公司后将重新匹配发运仓库。':'发运仓库 '+editor.ship_org_code):null,\n      h('details',null,h('summary',{style:{cursor:'pointer'}},'其他订单字段')"), ("['item_code','物料编码'],['customer_item','客户料号'],['quantity','数量']", "['customer_item','客户料号'],['specification','型号'],['item_code','物料编码'],['quantity','数量']"), ("['description','物料名称'],['specification','规格']", "['description','物料名称']"), ('const shown=extra?itemFields:itemFields.slice(0,7);', 'const shown=extra?itemFields:itemFields.slice(0,8);'), ("const props={'aria-label':name,value,disabled:inactive", "const props={'aria-label':name,'aria-required':required,value,disabled:inactive"), ('...shown.map(it=>it[1]),', "...shown.map(([key,label])=>key==='item_code'?label+'（必填）':label),"), ("['item_code','customer_item','request_date'].includes(k)", "['item_code','customer_item','specification','request_date'].includes(k)"), ("      if(field==='business_entity'&&companies.length){", "      const itemOptions=field==='item_code'&&row&&src&&editor.item_candidates?.[src];\n      if(Array.isArray(itemOptions)&&itemOptions.length&&!customerChanged&&!own(changes,row.key+'.customer_item')&&!own(changes,row.key+'.specification')){\n        controlNode=h('div',{style:{display:'grid',gap:4}},\n          input(),h('select',{'aria-label':name+'候选',value:'',disabled:inactive,\n            style:{...control,width:'100%',minWidth:0},onChange:e=>{if(e.target.value)bind(local,e.target.value,base);}},\n            h('option',{value:''},'选择匹配料号'),...itemOptions.map(code=>h('option',{key:code,value:code},code))));\n      }else if(field==='business_entity'&&companies.length){")]

def _previous_line_editor(data):
    data = _customer_review_client(data)
    if hashlib.sha256(data).hexdigest() != "d377a6ed5976995ccd08bf2298ffc7bd67f4a1a60522bbeed8563decc864d14b":
        return data
    text = data.decode("utf-8")
    for old, new in ORDER_LINE_LABELS:
        text = text.replace(old, new, 1)
    data = text.encode("utf-8")
    if hashlib.sha256(data).hexdigest() != "b45db219a7f60e69a9b70164ca6cf08fa960b50ce4bc51a26c7b28da74812574":
        raise ValueError("Order line review asset mismatch")
    return data


REVIEW_PATCH = [('    const defaults=editor.business_defaults||editor.defaults||{};', "    const defaults=editor.business_defaults||editor.defaults||{};\n    const quoteHeaderChanged=['customer_name','account_number','business_entity','currency','customer_po']\n      .some(field=>own(changes,'header.'+field));\n    function selectedQuote(row){\n      if(!row||row.source==null||own(changes,row.key+'.unit_price'))return null;\n      const path='lines.'+row.source+'.item_code';\n      const options=editor.item_price_options?.[path];\n      if(!options)return null;\n      const itemKey=row.key+'.item_code';\n      const code=own(changes,itemKey)?changes[itemKey]:plain(lines[row.source].item_code);\n      if(!code)return null;\n      if(quoteHeaderChanged||['unit','price_basis','customer_item','specification'].some(k=>own(changes,row.key+'.'+k))){\n        return {status:'needs_context'};\n      }\n      if(!own(changes,itemKey))return null;\n      return own(options,code)?options[code]:{status:'needs_context'};\n    }\n    const quoteHints={found:'已填入该料号的客户最近历史价。',not_found:'没有符合当前条件的历史价，请填写单价。',\n      unavailable:'历史价查询暂未完成，可填写单价或重新读取草稿。',needs_context:'请核对当前物料和取价条件。'};"), ('      const value=own(changes,local)?changes[local]:base;\n      const issue=', "      const quote=row&&['unit_price','price_basis'].includes(field)?selectedQuote(row):null;\n      const quoted=quote?.status==='found';\n      const quotedValue=field==='unit_price'?(quoted?plain(quote.unit_price):''):(quoted?plain(quote.price_basis):base);\n      const value=own(changes,local)?changes[local]:quote?quotedValue:base;\n      const issue="), ("      const flag=recheck?'待核':modified?", "      const flag=field==='unit_price'&&quote?(quoted?'规则默认':absent?'待补':'待核'):recheck?'待核':modified?"), ('      const description=[recheck?', "      const description=quote&&field==='unit_price'?(quoteHints[quote.status]+(quoted&&quote.price_basis==='unknown'?' 历史价的含税口径待核对。':'')):[recheck?"), ("      const props={'aria-label':name,'aria-required':required,value,disabled:inactive,onChange:e=>bind(local,e.target.value,base),", "      const props={'aria-label':name,'aria-required':required,value,disabled:inactive,onChange:e=>{\n        const inputValue=e.target.value;\n        if(field==='unit_price'&&row&&(quote||own(changes,row.key+'.item_code'))){\n          setChanges(old=>{\n            const next={...old,[local]:inputValue}, basis=row.key+'.price_basis';\n            if(quoted&&!own(old,basis))next[basis]=quote.price_basis;\n            return next;\n          });setNotice('');\n        }else bind(local,inputValue,base);\n      },"), ("    const confirmOrder=()=>invoke('confirm_order',{order_id:id,revision,...(dirty?{changes:buildChanges()}:{})});", "    const confirmOrder=()=>{\n      const updated=buildChanges(),shown={};\n      if(!changedLayout){\n        for(const row of layout){\n          const key=row.key+'.item_code';\n          if(own(changes,key)&&selectedQuote(row)?.status==='found')shown['lines.'+row.source+'.item_code']=changes[key];\n        }\n      }\n      if(Object.keys(shown).length)updated.shown_item_prices=shown;\n      return invoke('confirm_order',{order_id:id,revision,...(dirty?{changes:updated}:{})});\n    };"), ('      const load=extra=>request(endpoint(extra),undefined,false,{signal:controller.signal,timeoutMs:15000});', "      const load=async extra=>{\n        const sales=expectedConnector==='sales-orders';\n        const options={signal:controller.signal,timeoutMs:sales?45000:15000};\n        try{return await request(endpoint(extra),undefined,false,options);}\n        catch(error){\n          if(!sales||controller.signal.aborted||!['project_request_timeout','project_connection_failed'].includes(error?.code))throw error;\n          return request(endpoint(extra),undefined,false,options);\n        }\n      };"), ('    const dirtyOrders=useRef(new Set());', '    const [selectedOrder,selectOrder]=useState(null),[openedOrders,setOpenedOrders]=useState(()=>new Set());\n    const dirtyOrders=useRef(new Set());'), ('    const availableActions=allActions.filter(a=>{', "    const batchRows=card.connector==='sales-orders'&&Array.isArray(card.sales_batch_rows)?card.sales_batch_rows.filter(row=>opaque(row?.order_id)):[];\n    const batchFailures=card.connector==='sales-orders'&&Array.isArray(card.sales_batch_failures)?card.sales_batch_failures:[];\n    const batch=!!(batchRows.length||batchFailures.length);\n    const selected=editors.some(e=>e.order_id===selectedOrder)?selectedOrder:editors[0]?.order_id;\n    const reviewAction=id=>allActions.find(a=>a?.kind==='invoke'&&a.connector==='sales-orders'&&a.action==='review'&&a.arguments?.order_id===id);\n    const availableActions=allActions.filter(a=>{\n      if(batch&&a?.action==='review'&&batchRows.some(row=>row.order_id===a.arguments?.order_id))return false;"), ('const run=async action=>{if(busy||readOnly)return;', 'const run=async action=>{\n      const rowId=action.arguments?.order_id;\n      const batchRead=!!rowId&&action===reviewAction(rowId)&&batchRows.some(row=>row.order_id===rowId)&&editable(rowId);\n      if(busy||(readOnly&&!batchRead))return;'), ("      ...editors.map(e=>h(SalesEditor,{key:sessionId+':'+e.order_id+':'+e.revision,editor:e,card,sessionId,parentJobId,actions:allActions,onRefresh,onDirty:dirty,readOnly:!editable(e.order_id),superseded:activeOrders instanceof Set&&!activeOrders.has(e.order_id)})),", "      batch?h('div',{style:{overflowX:'auto',margin:'8px 0 12px'}},\n        h('table',{'aria-label':'本批订单复核清单',style:{width:'100%',borderCollapse:'collapse',textAlign:'left'}},\n          h('thead',null,h('tr',null,...['客户采购单号','客户','来源文件','状态','复核'].map(s=>h('th',{key:s,scope:'col',style:{padding:'6px 8px',whiteSpace:'nowrap'}},s)))),\n          h('tbody',null,...batchRows.map(row=>{\n            const detail=editors.find(e=>e.order_id===row.order_id),action=reviewAction(row.order_id);\n            const sources=Array.isArray(row.source_names)?row.source_names:[];\n            const status=({review_deferred:'可按单查看',submitted:'已建单',approved:'已审核',archived:'已归档',prepared:'待确认'})[row.status]\n              ||(row.can_prepare===false?'待补充':'待复核');\n            const cellStyle={padding:'6px 8px',borderTop:'1px solid var(--dsw-alias-border-l2,#dde5df)',overflowWrap:'anywhere'};\n            return h('tr',{key:row.order_id},...[row.customer_po||'待补单号',row.customer_name||'待补客户',sources.join('、')||'—',status]\n              .map((v,i)=>h('td',{key:i,style:cellStyle},v)),\n              h('td',{style:cellStyle},h('button',{type:'button',className:'mm-soft-button',disabled:busy||(!detail&&(!action||!editable(row.order_id))),\n                'aria-pressed':selected===row.order_id,\n                onClick:()=>{if(!detail){if(action)void run(action);return;}\n                  setOpenedOrders(old=>new Set([...old,selected,row.order_id]));selectOrder(row.order_id);}},\n                detail&&selected===row.order_id?'正在查看':'查看明细')));\n          }),...batchFailures.map((f,i)=>h('tr',{key:'failure-'+i},h('td',{colSpan:2},'未提取订单'),\n            h('td',null,text(f?.name||'附件',300)),h('td',{colSpan:2},f?.stage==='unsupported'?'格式暂不支持，请转换后重传。':'识别未完成，请重试该文件。')))))):null,\n      ...editors.filter(e=>!batch||e.order_id===selected||openedOrders.has(e.order_id)).map(e=>\n        h('div',{key:sessionId+':'+e.order_id+':'+e.revision,hidden:batch&&selected!==e.order_id},\n          h(SalesEditor,{editor:e,card,sessionId,parentJobId,actions:allActions,onRefresh,onDirty:dirty,readOnly:!editable(e.order_id),superseded:activeOrders instanceof Set&&!activeOrders.has(e.order_id)}))),")]

QUOTE_BASIS_PATCH = (
    ("""      if(quoteHeaderChanged||['unit','price_basis','customer_item','specification'].some(k=>own(changes,row.key+'.'+k))){""",
     """      const basisChanged=own(changes,row.key+'.price_basis');
      const basisForCode=changes[row.key+'.confirmedBasisCode']===code;
      if(quoteHeaderChanged||(basisChanged&&!basisForCode)||['unit','customer_item','specification'].some(k=>own(changes,row.key+'.'+k))){"""),
    ("""        if(field==='unit_price'&&row&&(quote||own(changes,row.key+'.item_code'))){""",
     """        if(field==='price_basis'&&quoted&&quote.price_basis==='unknown'){
          const itemKey=row.key+'.item_code';
          const code=own(changes,itemKey)?changes[itemKey]:plain(lines[row.source].item_code);
          setChanges(old=>({...old,[local]:inputValue,[row.key+'.confirmedBasisCode']:code}));
          setNotice('');
        }else if(field==='unit_price'&&row&&(quote||own(changes,row.key+'.item_code'))){"""),
    ("""        }else bind(local,inputValue,base);
      },""",
     """        }else if(field==='item_code'&&row){
          setChanges(old=>{
            const next={...old}, marker=row.key+'.confirmedBasisCode';
            if(inputValue===base)delete next[local];else next[local]=inputValue;
            if(own(next,marker)&&next[marker]!==inputValue){
              delete next[marker];if(!own(next,row.key+'.unit_price'))delete next[row.key+'.price_basis'];
            }
            return next;
          });setNotice('');
        }else bind(local,inputValue,base);
      },"""),
    ("""onChange:e=>{if(e.target.value)bind(local,e.target.value,base);}""",
     """onChange:e=>{if(e.target.value)props.onChange(e);}"""),
    ("""      return result;
    }
    async function invoke(action,args){""",
     """      layout.forEach((row,i)=>{
        const quote=selectedQuote(row),basis=changes[row.key+'.price_basis'];
        if(own(changes,row.key+'.confirmedBasisCode')&&['inclusive','exclusive'].includes(basis)
            &&quote?.status==='found'&&quote.price_basis==='unknown'){
          result['lines.'+i+'.unit_price']=plain(quote.unit_price);
        }
      });
      return result;
    }
    async function invoke(action,args){"""),
)


def order_confirm_client(data):
    data = _previous_line_editor(data)
    if hashlib.sha256(data).hexdigest() != "b45db219a7f60e69a9b70164ca6cf08fa960b50ce4bc51a26c7b28da74812574":
        return data
    text=data.decode("utf-8")
    for before, after in (*REVIEW_PATCH, *QUOTE_BASIS_PATCH):
        if text.count(before)!=1:
            raise ValueError("Sales review source mismatch")
        text=text.replace(before,after,1)
    result=text.encode("utf-8")
    if hashlib.sha256(result).hexdigest() != "77b790440a1f142f4e1393141e891bba9cbcf8c080b322dba4b5fe76f334c5ec":
        raise ValueError("Sales review asset digest mismatch")
    return result
