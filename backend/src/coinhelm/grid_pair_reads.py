"""Bounded, read-only recovery proof hydration; no cross-operation cache."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal

TERMINAL = {'Filled', 'Cancelled', 'Deactivated', 'Rejected', 'PartiallyFilledCanceled'}


class PairReadOperation:
    """Only immutable terminal facts survive between checks in one quote/apply.

    The underlying client and cache are never retained after that operation.
    Position, open orders, book, wallet, fees and risk always remain native reads.
    """
    def __init__(self, client):
        self.client = client
        self.pair_terminal_history = {}
        self.pair_execution_windows = {}

    def __getattr__(self, name):
        return getattr(self.client, name)


class PairReadSnapshot:
    def __init__(self, client, symbol):
        self.client = client
        self.symbol = symbol
        opened = client.open_orders_for_symbol(symbol).get('list')
        if not isinstance(opened, list):
            raise ValueError('There is no confirmed list of open orders.')
        self.opened = deepcopy(opened)
        self.history = {}
        self.terminal = getattr(client, 'pair_terminal_history', {})
        self.windows = getattr(client, 'pair_execution_windows', {})

    def __getattr__(self, name):
        return getattr(self.client, name)

    def open_orders_for_symbol(self, symbol):
        if symbol != self.symbol:
            raise ValueError('The order snapshot symbol does not match.')
        return {'list': deepcopy(self.opened)}

    def order_history(self, symbol, order_link_id=''):
        return deepcopy(self.history[(symbol, order_link_id)])

    def execution_history_window(self, symbol, *, start_ms, end_ms):
        return deepcopy(self.windows[(symbol, start_ms, end_ms)])

    def prepare(self, orders, exact_order, missing_identity):
        # Hydrate distinct owned identities only; never broaden to account history.
        keys = {}
        for order in orders:
            keys[(order['symbol'], order['order_link_id'])] = order
        def read_history(item):
            key, order = item
            opened = [row for row in self.opened
                      if row.get('orderLinkId') == order['order_link_id']
                      or (order.get('exchange_order_id') and
                          str(row.get('orderId')) == str(order['exchange_order_id']))]
            if opened:
                return key, {'list': opened}
            if key in self.terminal:
                return key, deepcopy(self.terminal[key])
            return key, self.client.order_history(key[0], order_link_id=key[1])
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix='pair-proof') as pool:
            for key, result in pool.map(read_history, keys.items()):
                self.history[key] = deepcopy(result)
            windows = set()
            terminal_keys = set()
            for key, order in keys.items():
                try:
                    fact, filled = exact_order(self, order)
                except missing_identity:
                    continue  # Caller still requires its exact zero-cancel checkpoint.
                if fact.get('orderStatus') in TERMINAL:
                    terminal_keys.add(key)
                if filled > Decimal(0):
                    windows.add((order['symbol'], int(fact['createdTime']), int(fact['updatedTime'])))
            def read_window(key):
                return key, self.client.execution_history_window(key[0], start_ms=key[1], end_ms=key[2])
            for key, result in pool.map(read_window, sorted(windows - self.windows.keys())):
                # Incomplete or malformed responses are still rejected by executions().
                self.windows[key] = deepcopy(result)
            for key in terminal_keys:
                self.terminal[key] = deepcopy(self.history[key])
