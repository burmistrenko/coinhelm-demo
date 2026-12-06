"""Shared durable rung identities for LONG and SHORT price-only ladder moves."""
from .grid_ledger import number


def saved_layout(state, side=None):
    state=state or {}
    return state.get('sides',{}).get(side,{}).get('layout') or state.get('layout') or {}


def rung_ranks(orders, saved, *, physical=False):
    """Use logical cells, never temporarily coincident native prices, as rungs.

    Split pieces of one cell remain one rung. Legacy unindexed orders retain
    their saved rank; only an unknown legacy layout is inferred from prices.
    """
    groups={}
    previous=saved.get('ranks') or {}
    keys=saved.get('keys') or {}
    for order in orders:
        identity=str(order['id'])
        index=order.get('interval_index',order.get('level_index'))
        if index is not None:key=f'cell:{index}'
        elif identity in keys:key=keys[identity]
        elif identity in previous:key=f'saved:{previous[identity]}'
        else:key=f"price:{number(order['price'],'price')}"
        groups.setdefault(key,[]).append(order)
    side=orders[0]['side'] if orders else 'Buy'
    def explicit_index(key):
        return int(key.split(':',1)[1]) if key.startswith('cell:') else None
    if physical:
        # Migrate a legacy inverted ladder without swapping native orders. Once
        # saved, retain that logical order through amendments and restarts.
        known = saved.get('ordering') == 'PHYSICAL' and all(
            all(str(o['id']) in previous for o in group) for group in groups.values())
        ordered = sorted(groups, key=lambda k: (min(previous[str(o['id'])] for o in groups[k]), k)) if known else sorted(
            groups, key=lambda k: ((-1 if side == 'Buy' else 1) * number(groups[k][0]['price'], 'price'), k))
    elif groups and all(explicit_index(k) is not None for k in groups):
        ordered=sorted(groups,key=explicit_index,reverse=side=='Buy')
    elif groups and all(all(str(o['id']) in previous for o in group) for group in groups.values()):
        # Average changes and a completed rung do not erase the relative order.
        ordered=sorted(groups,key=lambda k:(min(previous[str(o['id'])] for o in groups[k]),k))
    else:
        ordered=sorted(groups,key=lambda k:((-1 if side=='Buy' else 1)*number(groups[k][0]['price'],'price'),k))
    return {str(o['id']):(rank,key) for rank,key in enumerate(ordered,1) for o in groups[key]}


def layout(proposal, average, *, physical=False):
    return dict(ordering='PHYSICAL' if physical else 'LOGICAL',anchor=str(number(average,'average')),ids=sorted(v['id'] for v in proposal),
                ranks={v['id']:v['rank'] for v in proposal},keys={v['id']:v['rungKey'] for v in proposal})


def next_amendment(proposal, orders, step):
    """Choose an existing order whose target is clear of other physical rungs.

    This orders outward/inward installations without parking a new cell on a
    not-yet-moved peer. Split pieces of one logical cell may share their rung.
    """
    step=number(step,'step');items={v['id']:v for v in proposal}
    physical=[o for o in orders if o.get('exchange_order_id') and o['status'] in {'OPEN','NEW','SUBMITTED'}]
    candidates=[]
    for order in physical:
        item=items.get(str(order['id']))
        if not item or number(item['before'],'price')==number(item['target'],'price'):continue
        occupied=[number(o['price'],'price') for o in physical if str(o['id'])!=item['id'] and
                  (items.get(str(o['id'])) or {}).get('rungKey')!=item['rungKey']]
        target=number(item['target'],'target')
        if all(abs(target-price)>=step for price in occupied):candidates.append(item)
    return max(candidates,key=lambda v:(abs(number(v['target'],'target')-number(v['before'],'before')),v['rank']),default=None)
