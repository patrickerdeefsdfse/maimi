"""Read-only ERP references for the interactive sales order review."""
import math
import re
import unicodedata
from collections import Counter
from contextlib import ExitStack, contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from time import monotonic

from .rules import normalize_name

CUSTOMERS = """
select account_number,party_name from (
 select account_number,party_name from (
   select s.account_number,h.party_name,
          upper(translate(h.party_name,'（） 　','()')) search_name
   from hz_parties h join hz_cust_accounts s on s.party_id=h.party_id
   where h.status='A' and s.status='A' {account_filter}
 ) where {match}
 order by case when search_name=:full_name then 0 else 1 end,
          {overlap} desc, length(search_name),account_number
) where rownum<=96
"""

ITEM_ROWS = """
 select msi.segment1 item_code,upper(trim(mci.customer_item_number)) customer_item,msi.primary_uom_code unit,
        min(mcix.preference_number) preference
 from mtl_customer_items mci
 join mtl_customer_item_xrefs mcix on mcix.customer_item_id=mci.customer_item_id
 join mtl_system_items_b msi on msi.inventory_item_id=mcix.inventory_item_id and msi.organization_id=82
 join hz_cust_accounts cust on cust.cust_account_id=mci.customer_id
 join hz_parties party on party.party_id=cust.party_id
 where cust.account_number=:account and {item_filter}
   and cust.status='A' and party.status='A' and nvl(mci.inactive_flag,'N') in ('N','2')
   and nvl(mcix.inactive_flag,'N') in ('N','2') and msi.enabled_flag='Y'
   and (msi.start_date_active is null or msi.start_date_active<=sysdate)
   and (msi.end_date_active is null or msi.end_date_active>=trunc(sysdate))
 group by msi.segment1,upper(trim(mci.customer_item_number)),msi.primary_uom_code
"""
ITEM_ORDER = "preference nulls last,item_code"
ITEMS = ("select item_code,customer_item,unit from (" + ITEM_ROWS.format(item_filter="upper(trim(mci.customer_item_number))=:customer_item")
         + f" order by {ITEM_ORDER}) where rownum<=:max_rows")

ACTIVE_ITEM = """msi.organization_id=82 and msi.enabled_flag='Y'
 and (msi.start_date_active is null or msi.start_date_active<=sysdate)
 and (msi.end_date_active is null or msi.end_date_active>=trunc(sysdate))"""
INTERNAL_ITEM = f"select msi.segment1 from mtl_system_items_b msi where {ACTIVE_ITEM} and msi.segment1=:code"
MODEL_TOKEN_PREDICATE = """(instr(upper({field}),:model)>0 and regexp_like(upper({field}),:boundary,'c'))"""
CUSTOMER_MODELS = f"""
select distinct msi.segment1 from mtl_customer_items ci
 join hz_cust_accounts cust on cust.cust_account_id=ci.customer_id
 join mtl_customer_item_xrefs x on x.customer_item_id=ci.customer_item_id
 join mtl_system_items_b msi on msi.inventory_item_id=x.inventory_item_id
 where {ACTIVE_ITEM} and cust.account_number=:account and cust.status='A'
 and nvl(ci.inactive_flag,'N') in ('N','2') and nvl(x.inactive_flag,'N') in ('N','2')
 and ({MODEL_TOKEN_PREDICATE.format(field='ci.customer_item_desc')}
      or {MODEL_TOKEN_PREDICATE.format(field='msi.description')})
"""
INVENTORY_MODELS = f"""select distinct msi.segment1 from mtl_system_items_b msi
 where {ACTIVE_ITEM} and {MODEL_TOKEN_PREDICATE.format(field='msi.description')}"""

HISTORY_ROWS = """
 select msi.segment1 item_code,l.unit_selling_price,h.booked_date,w.latest_pickup_date,l.order_quantity_uom,
        w.latest_pickup_date price_date,h.header_id price_header_id,l.line_id price_line_id,w.delivery_detail_id
 from hz_cust_accounts a join hz_parties p on p.party_id=a.party_id
 join oe_order_headers_all h on h.sold_to_org_id=a.cust_account_id
 join oe_order_lines_all l on l.header_id=h.header_id and l.org_id=h.org_id
 join hr_operating_units ou on ou.organization_id=h.org_id
 join gl_ledgers ledger on ledger.ledger_id=ou.set_of_books_id
 join mtl_system_items_b msi on msi.inventory_item_id=l.inventory_item_id and msi.organization_id=82
 join wsh_delivery_details w on w.source_line_id=l.line_id and w.source_code='OE'
 where a.account_number=:account and p.party_name=:customer_name
   and ledger.description=:entity and w.released_status not in ('R','D')
   and w.latest_pickup_date is not null
   and h.transactional_curr_code=:currency and {item_filter}
   and l.ordered_quantity>0 and l.unit_selling_price>0 and nvl(l.cancelled_flag,'N')='N'
   and nvl(h.cancelled_flag,'N')='N' and nvl(l.line_category_code,'ORDER')='ORDER'
   and nvl(h.flow_status_code,'ENTERED')<>'CANCELLED' and nvl(l.flow_status_code,'ENTERED')<>'CANCELLED'
   and (:exclude_po is null or h.cust_po_number is null or h.cust_po_number<>:exclude_po)
   and (:unit is null or l.order_quantity_uom=:unit)
"""
HISTORY_ORDER = "price_date desc nulls last,price_header_id desc,price_line_id desc,delivery_detail_id desc"
HISTORY_FIELDS = "unit_selling_price,booked_date,latest_pickup_date,order_quantity_uom,price_date"
HISTORY = (f"select {HISTORY_FIELDS} from (" + HISTORY_ROWS.format(item_filter="msi.segment1=:item")
           + f" order by {HISTORY_ORDER}) where rownum=1")

USED_POS = """
with customer as (select cust_account_id from hz_cust_accounts where account_number=:account)
select distinct h.cust_po_number,0 from customer s join oe_order_headers_all h
 on h.sold_to_org_id=s.cust_account_id where h.cust_po_number like :prefix
union all
select null,count(h.header_id) from customer s join oe_order_headers_all h on h.sold_to_org_id=s.cust_account_id
 where h.creation_date>=to_date(:day,'YYYYMMDD') and h.creation_date<to_date(:day,'YYYYMMDD')+1
 and nvl(h.cancelled_flag,'N')<>'Y' and nvl(h.flow_status_code,'ENTERED')<>'CANCELLED'
 and (h.order_category_code='ORDER' or (nvl(h.order_category_code,'MIXED')='MIXED' and exists
     (select 1 from oe_order_lines_all l where l.header_id=h.header_id and l.line_category_code='ORDER'
      and l.ordered_quantity>0 and nvl(l.cancelled_flag,'N')<>'Y')))
"""

DOMESTIC_DEFAULTS = """
select distinct t.transaction_type_id,tl.name,mp.organization_code from oe_transaction_types_all t
 join oe_transaction_types_tl tl on tl.transaction_type_id=t.transaction_type_id
 left join mtl_parameters mp on mp.organization_id=t.warehouse_id
 where t.org_id=(select min(operating_unit_id) from xle_le_ou_ledger_v
                 where legal_entity_name=:entity having count(distinct operating_unit_id)=1)
 and t.transaction_type_code='ORDER' and tl.name like '%内销-出货订单'
 and (t.start_date_active is null or t.start_date_active<=sysdate)
 and (t.end_date_active is null or t.end_date_active>=trunc(sysdate))
"""

def _value(text, maximum=240):
    if not isinstance(text,str) or any(ord(char)<32 for char in text):
        return ''
    text=text.strip()
    return text if len(text)<=maximum else ''

# Only fold full-width keyboard letters and digits; preserve punctuation and leading zeros.
_PART_ASCII = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_PART_WIDTHS = {ord(c) + 0xFEE0: c for c in _PART_ASCII}


def _part_key(raw):
    return _value(raw).translate(_PART_WIDTHS).upper()


def _stem(name):
    name=unicodedata.normalize('NFKC',name).casefold()
    compact=''.join(char for char in name if char.isalnum())
    return re.sub(r'(?:样例买方戊有限公司|有限责任公司|有限公司|有限合伙|公司)$','',compact) or compact

def _terms(stem):
    return {stem[i:i+size] for size in (1,2,3) for i in range(len(stem)-size+1)}

def _rank(query,candidates):
    # Rare character sequences carry more information than ubiquitous legal suffixes.
    # Fit weights on the local shortlist. No customer-directory data leaves the process.
    stem=_stem(query)
    sets=[_terms(_stem(row['name'])) for row in candidates]
    needle=_terms(stem)
    frequency=Counter(t for terms in sets for t in terms)
    def weight(term):
        return (1+math.log((len(sets)+1)/(frequency[term]+1)))**2 * len(term)
    weights={term:weight(term) for term in frequency.keys() | needle}
    query_weight=sum(weights[t] for t in needle)
    def key(pair):
        row,terms=pair
        other=_stem(row['name'])
        same=normalize_name(row['name']).casefold()==normalize_name(query).casefold()
        common=sum(weights[t] for t in needle&terms)
        denom=math.sqrt(query_weight*sum(weights[t] for t in terms))
        cosine=common/denom if denom else 0
        score=.70*cosine+.30*SequenceMatcher(None,stem,other,autojunk=False).ratio()
        return (not same, stem!=other, -score, row['name'], row['account_number'])
    return [row for row,_ in sorted(zip(candidates,sets),key=key)]

def rerank_customers(query,candidates,ranker):
    """Optional employee-scoped model callback. Receives just query and indexed names.

    The callback returns a complete zero-based permutation. Protect exact matches,
    the directory membership, and the fallback order when the callback is unavailable.
    """
    if ranker is None or len(candidates)<2:
        return candidates
    if normalize_name(candidates[0]['name']).casefold()==normalize_name(query).casefold():
        return candidates
    try:
        indices=ranker(query,[{'index':i,'name':row['name']} for i,row in enumerate(candidates)])
    except Exception:
        return candidates
    if (not isinstance(indices,list) or any(type(i) is not int for i in indices)
            or sorted(indices)!=list(range(len(candidates)))):
        return candidates
    return [candidates[i] for i in indices]

class SalesReference:
    def __init__(self,oracle_gateway,*,ranker=None,directory=None):
        self.gateway=oracle_gateway
        self.ranker=ranker
        self.directory=directory
        self._connections=None
        self._session=None
        self._warehouses={}

    def warehouse_exists(self, code):
        last=self._warehouses.get(code)
        if last and monotonic()-last[0]<60:
            return last[1]
        rows=self._read("select count(*) from mtl_parameters where organization_code=:code", {"code":code})
        found=rows[0][0]==1
        self._warehouses[code]=(monotonic(),found)
        return found

    @contextmanager
    def session(self,*,timeout=12):
        """Use a single consistent Oracle snapshot and per-order memoization."""
        if self._connections is not None:
            yield self
            return
        scoped=SalesReference(self.gateway,ranker=self.ranker,directory=self.directory)
        with ExitStack() as stack:
            scoped._connections=stack
            scoped._deadline=monotonic()+timeout
            try:
                yield scoped
            finally:
                scoped._session=None
                scoped._connections=None

    def _read(self,sql,binds):
        if self._connections is None:
            with self.session() as scope:
                return scope._read(sql,binds)
        if self._session is None:
            conn=self._connections.enter_context(self.gateway.connect())
            cur=self._connections.enter_context(conn.cursor())
            conn.call_timeout=8000
            cur.execute('set transaction read only')
            self._session=(conn,cur,{},self._deadline)
        conn,cur,cache,deadline=self._session
        key=(sql,tuple(sorted(binds.items())))
        if key in cache:
            return cache[key]
        ms=int((deadline-monotonic())*1000)
        if ms<1:
            raise TimeoutError('Oracle 参考资料查询超时。')
        conn.call_timeout=min(ms,8000)
        cur.execute(sql,binds)
        rows=cur.fetchall()
        cache[key]=rows
        return rows

    def customers(self,query,*,account_number=None,limit=8):
        query=_value(query)
        full=normalize_name(query).upper()
        stem=_stem(query).upper()
        if account_number is None and len(stem)<2:
            return []
        if account_number is not None and not _value(account_number,80):
            return []
        bound=max(1,min(20,int(limit)))
        if self.directory is not None:
            cached=self.directory.shortlist(query, _value(account_number,80))
            if cached is not None:
                return rerank_customers(query, _rank(query,cached)[:bound], self.ranker)
        account_filter=''
        binds={'full_name':full}
        if account_number is not None:
            if not _value(account_number,80):
                return []
            account_filter='and s.account_number=:account'
            binds['account']=account_number.strip()
        # A partial or slightly mistyped name should still retrieve alternatives.
        grams=list(dict.fromkeys(stem[i:i+2] for i in range(len(stem)-1)))
        if len(grams)>10:
            grams=[grams[round(i*(len(grams)-1)/9)] for i in range(10)]
        predicates=[]
        for i,gram in enumerate(grams):
            binds['g'+str(i)]=gram
            predicates.append(f'instr(search_name,:g{i})>0')
        expression=' + '.join(f'case when {predicate} then 1 else 0 end' for predicate in predicates) or 'length(search_name)*0'
        match='1=1' if account_filter else ' or '.join(['search_name=:full_name', *predicates])
        sql=CUSTOMERS.format(account_filter=account_filter,match=match,overlap='('+expression+')')
        rows=[{'name':str(name),'account_number':str(account)} for account,name in self._read(sql,binds)]
        short=_rank(query,rows)[:max(1,min(20,int(limit)))]
        return rerank_customers(query,short,self.ranker)

    def items(self,account_number,customer_item,business_entity=None,*,limit=8):
        account,item=_value(account_number,80),_part_key(customer_item)
        if not account or not item:
            return []
        rows=self._read(ITEMS,dict(account=account,customer_item=item,max_rows=max(1,min(20,int(limit)))))
        return [dict(item_code=str(code),customer_item=str(ref),unit=unit) for code,ref,unit in rows]

    def items_many(self,account_number,customer_items,*,limit=8):
        account=_value(account_number,80)
        requested={raw:_part_key(raw) for raw in customer_items if _value(raw)}
        items=sorted(set(requested.values()))
        if not items or not account:
            return {}
        if len(items)>64:
            raise ValueError("单批客户料号超过查询上限。")
        binds={f"part{i}":part for i,part in enumerate(items)}
        params=",".join(":"+k for k in binds)
        rows_sql=ITEM_ROWS.format(item_filter=f"upper(trim(mci.customer_item_number)) in ({params})")
        sql=("select item_code,customer_item from (select r.*,row_number() over "
             f"(partition by customer_item order by {ITEM_ORDER}) as item_rank from ({rows_sql}) r) "
             "where item_rank<=:max_rows order by customer_item,item_rank")
        grouped={}
        for code,part in self._read(sql,binds|{"account":account,"max_rows":max(1,min(20,int(limit)))}):
            grouped.setdefault(str(part),[]).append(str(code))
        return {raw:grouped[key] for raw,key in requested.items() if key in grouped}

    def inventory_code(self, code):
        code = _value(code, 80)
        rows = self._read(INTERNAL_ITEM, {"code":code.upper()}) if code else []
        return str(rows[0][0]) if len(rows)==1 else None

    def items_by_model(self, account_number, model, *, customer_only=False):
        model = _value(model, 120).upper()
        if len(model)<2 or not any(char.isalnum() for char in model):
            return []
        # Escape ERE metacharacters. The endpoints prevent matching a shorter variant of a model.
        literal = re.sub(r'([.\\^$*+?{}\[\]|()])',r'\\\1',model)
        boundary = '(^|[^A-Z0-9_-])' + literal + '($|[^A-Z0-9_-])'
        if len(boundary.encode("utf-8"))>500:
            return []
        binds = {"model":model, "boundary":boundary}
        account = _value(account_number,80)
        sources = [(CUSTOMER_MODELS, binds|{"account":account})] if account else []
        if not customer_only:
            sources.append((INVENTORY_MODELS, binds))
        for sql, params in sources:
            rows = self._read("select * from ("+sql+" order by 1) where rownum<=9",params)
            if rows:
                return [str(row[0]) for row in rows]
        return []

    def domestic_defaults(self,business_entity):
        entity=_value(business_entity)
        if not entity:
            return None
        rows=self._read(DOMESTIC_DEFAULTS,dict(entity=entity))
        if len(rows)!=1 or not rows[0][2]:
            return None
        _,order_type,ship_org_code=rows[0]
        return dict(order_type=order_type,ship_org_code=ship_org_code)

    def price_basis_issue(self, requested):
        labels={"inclusive":"含税","exclusive":"未税"}
        configured=self.gateway.settings.history_price_basis
        if requested not in labels or requested==configured:
            return None
        if configured not in labels:
            return f"本行要求{labels[requested]}价，Oracle 历史单价的税价口径尚未配置，未查询历史发货价。请核对后填写单价。"
        return f"本行要求{labels[requested]}价，Oracle 历史单价按{labels[configured]}计价，未查询历史发货价。请核对计价口径和单价。"

    def _price_context(self,account_number,customer_name,business_entity,currency,price_basis,unit,exclude_po):
        currency=_value(currency,12).upper()
        if currency in ('RMB','人民币'):
            currency='CNY'
        binds=dict(account=_value(account_number,80),customer_name=_value(customer_name),
                   entity=_value(business_entity),currency=currency)
        if not all(binds.values()) or not re.fullmatch('[A-Z]{3}',currency):
            return None
        basis=self.gateway.settings.history_price_basis
        if basis not in ('inclusive','exclusive'):
            basis='unknown'
        if price_basis not in ('unknown',None,basis):
            return None
        binds['exclude_po']=_value(exclude_po) or None
        binds['unit']=_value(unit,25).upper() if unit is not None else None
        if unit is not None and not binds['unit']:
            return None
        return binds,basis

    @staticmethod
    def _quote(row,basis,currency):
        value,booked,pickup,uom,price_date=row
        return dict(price=str(value),price_basis=basis,currency=currency,unit=uom,
                    booked_date=booked.isoformat() if booked else None,latest_pickup_date=pickup.isoformat() if pickup else None,
                    price_date=price_date.isoformat() if price_date else None,
                    requires_confirmation=True)

    def price(self,account_number,customer_name,item_code,business_entity,currency,price_basis='unknown',*,unit=None,exclude_po=None):
        context=self._price_context(account_number,customer_name,business_entity,currency,price_basis,unit,exclude_po)
        item=_value(item_code)
        if not context or not item:
            return None
        binds,basis=context
        rows=self._read(HISTORY,binds|{"item":item})
        return self._quote(rows[0],basis,binds["currency"]) if rows else None

    def prices(self,account_number,customer_name,items,business_entity,currency,price_basis='unknown',*,unit=None,exclude_po=None):
        """Fetch the latest applicable row per material in one database round trip."""
        context=self._price_context(account_number,customer_name,business_entity,currency,price_basis,unit,exclude_po)
        codes=sorted({code for item in items if (code:=_value(item))})
        if not context or not codes:
            return {}
        if len(codes)>64:
            raise ValueError("单批物料超过查询上限。")
        binds,basis=context
        item_binds={f"item{i}":code for i,code in enumerate(codes)}
        params=",".join(":"+k for k in item_binds)
        rows_sql=HISTORY_ROWS.format(item_filter=f"msi.segment1 in ({params})")
        sql=(f"select item_code,{HISTORY_FIELDS} from (select r.*,row_number() over "
             f"(partition by item_code order by {HISTORY_ORDER}) as price_rank from ({rows_sql}) r) where price_rank=1")
        return {str(item):self._quote(values,basis,binds["currency"]) for item,*values in self._read(sql,binds|item_binds)}

    def reviewed_items_many(self, account_number, customer_items):
        """Resolve reviewed test-workbook pairs while their EBS cross references await import."""
        import hashlib
        import json
        from .oracle_test_validation import TEST_TARGET, is_test_target

        account = _value(account_number, 80)
        requested = {raw: _part_key(raw) for raw in customer_items if _value(raw)}
        if not account or not requested or self.directory is None or not is_test_target(self.gateway.target_status()):
            return {}
        if len(set(requested.values())) > 64:
            raise ValueError("单批客户料号超过查询上限。")
        try:
            pins = set(json.loads(self.directory.path.with_name("reviewed-test-pairs.json").read_bytes()))
        except FileNotFoundError:
            return {}
        if not pins:
            return {}
        binds = {f"part{i}": value for i, value in enumerate(sorted(set(requested.values())))}
        params = ",".join(":" + key for key in binds)
        sql = f"""
            select distinct upper(trim(x.customer_item_number)), msi.segment1
              from mtl_ci_xrefs_interface x
              join mtl_ci_interface ci on ci.customer_id=x.customer_id
               and ci.customer_item_number=x.customer_item_number
              join hz_cust_accounts a on a.cust_account_id=x.customer_id
              join hz_parties h on h.party_id=a.party_id
              join mtl_system_items_b msi on msi.inventory_item_id=x.inventory_item_id
             where upper(sys_context('USERENV','SERVICE_NAME'))=:test_service
               and a.account_number=:account and a.status='A' and h.status='A'
               and upper(trim(x.customer_item_number)) in ({params})
               and x.master_organization_id=82 and {ACTIVE_ITEM}
               and ci.item_definition_level=1 and x.item_definition_level=1
               and ci.transaction_type='CREATE' and x.transaction_type='CREATE'
               and ci.process_flag='1' and x.process_flag='1'
               and ci.inactive_flag='2' and x.inactive_flag='2'
               and ci.lock_flag='N' and x.lock_flag='N'
               and not exists (
                   select 1 from mtl_customer_items effective
                    where effective.customer_id=x.customer_id
                      and upper(trim(effective.customer_item_number))=upper(trim(x.customer_item_number)))
        """
        grouped = {}
        for part, code in self._read(sql, binds | {"account": account, "test_service": TEST_TARGET["service_name"].upper()}):
            grouped.setdefault(part, set()).add(code)
        result = {}
        for raw, part in requested.items():
            choices = grouped.get(part, set())
            if len(choices) == 1:
                code, = choices
                key = json.dumps([account, part, code], ensure_ascii=True, separators=(",", ":")).encode()
                if hashlib.sha256(key).hexdigest() in pins:
                    result[raw] = [code]
        return result

    def used_po_sequences(self,account_number,date_prefix,*,separator='',business_entity=None):
        account=_value(account_number,80)
        if not account or not isinstance(date_prefix,str) or not re.fullmatch('[0-9]{8}',date_prefix) or separator:
            raise ValueError('须提供客户账号和八位采购日期。')
        datetime.strptime(date_prefix,'%Y%m%d')
        used=set()
        for value,today_orders in self._read(USED_POS,dict(account=account,prefix=date_prefix+'%',day=date_prefix)):
            if today_orders:
                used.add(int(today_orders))
            tail=str(value)[8:]
            if re.fullmatch('[0-9]{2,12}',tail) and int(tail)>0:
                used.add(int(tail))
        return used
