"""Fractal strategies and accounting conventions for the ETH carry experiment."""
from dataclasses import dataclass

from fractal.core.base import Action, ActionToTake, BaseStrategy, BaseStrategyParams, NamedEntity
from fractal.core.entities import (
    SimpleLendingEntity, SimplePerpEntity, SimpleSpotExchange,
    SimpleSpotExchangeGlobalState,
)
from fractal.strategies.basis_trading_strategy import (
    BasisTradingStrategy, BasisTradingStrategyHyperparams,
)

INITIAL = 10_000.0
SPOT_SHARE = 0.45
SPOT_FEE, PERP_FEE = 0.0010, 0.0005
SLIPPAGE = 0.0001
LENDING_GAS = 2.0
SWITCH_COST = 4.0
SIM_MAX_LEVERAGE = 20.0


@dataclass
class SpotState(SimpleSpotExchangeGlobalState):
    carry: float = 0.0
    vol: float = 0.0
    review: bool = False
    final: bool = False

    @property
    def price(self):
        return self.close


def action(entity, verb, **args):
    return ActionToTake(entity, Action(verb, args))


def close_pair(spot, perp):
    actions = []
    if perp.size:
        actions.append(action('HEDGE', 'open_position', amount_in_product=-perp.size))
    if spot.internal_state.amount:
        actions.append(action('SPOT', 'sell', amount_in_product=spot.internal_state.amount))
    return actions


def register_pair(strategy, spot_cost, perp_cost):
    strategy.register_entity(NamedEntity('LENDING', SimpleLendingEntity()))
    strategy.register_entity(NamedEntity('SPOT', SimpleSpotExchange(trading_fee=spot_cost)))
    strategy.register_entity(NamedEntity(
        'HEDGE', SimplePerpEntity(trading_fee=perp_cost, max_leverage=SIM_MAX_LEVERAGE)
    ))


@dataclass
class CarryParams(BaseStrategyParams):
    mode: str = 'adaptive'
    entry: float = 0.02
    exit_spread: float = 0.04
    vol_limit: float = float('inf')
    stop_leverage: float = 4.0
    cost_multiple: float = 1.0
    lend_idle: bool = True


class CarryStrategy(BaseStrategy[CarryParams]):
    def set_up(self):
        multiple = self._params.cost_multiple
        self.spot_cost = multiple * (SPOT_FEE + SLIPPAGE)
        self.perp_cost = multiple * (PERP_FEE + SLIPPAGE)
        register_pair(self, self.spot_cost, self.perp_cost)
        self.started = False
        self.liquidations = 0
        self.margin_exits = 0
        self.disabled = False

    def predict(self):
        spot = self.get_entity('SPOT')
        perp = self.get_entity('HEDGE')
        lending = self.get_entity('LENDING')
        state = spot.global_state
        held = spot.internal_state.amount > 0
        if held and perp.size == 0:
            self.liquidations += 1
            self.disabled = True
            return close_pair(spot, perp)
        if state.final:
            if lending.balance > 0:
                return self.withdraw_lending(lending.balance, for_trade=False)
            return close_pair(spot, perp)
        if not self.started:
            self.started = True
            if self._params.mode == 'static':
                return self.allocate(INITIAL) + self.enter(INITIAL * SPOT_SHARE, state.close)
            if self._params.lend_idle:
                return [action('LENDING', 'deposit', amount_in_notional=INITIAL - SWITCH_COST)]
            return self.allocate(INITIAL)
        if self.disabled or self._params.mode == 'static':
            return []
        if held and perp.leverage >= self._params.stop_leverage:
            self.margin_exits += 1
            return self.exit_pair(spot, perp)
        if not state.review:
            return []
        if held and (state.carry < self._params.entry - self._params.exit_spread
                     or state.vol > self._params.vol_limit):
            return self.exit_pair(spot, perp)
        if not held and state.carry >= self._params.entry and state.vol <= self._params.vol_limit:
            if self._params.lend_idle:
                investable = lending.balance - SWITCH_COST
                return self.withdraw_lending(lending.balance, for_trade=True) + self.enter(
                    investable * SPOT_SHARE, state.close,
                )
            target = (spot.balance + perp.balance) * SPOT_SHARE
            cash = spot.internal_state.cash
            transfer = target - cash
            if transfer > 0:
                moves = [action('HEDGE', 'withdraw', amount_in_notional=transfer),
                         action('SPOT', 'deposit', amount_in_notional=transfer)]
            elif transfer < 0:
                moves = [action('SPOT', 'withdraw', amount_in_notional=-transfer),
                         action('HEDGE', 'deposit', amount_in_notional=-transfer)]
            else:
                moves = []
            return moves + self.enter(target, state.close)
        return []

    def allocate(self, total):
        spot_cash = total * SPOT_SHARE
        return [action('SPOT', 'deposit', amount_in_notional=spot_cash),
                action('HEDGE', 'deposit', amount_in_notional=total - spot_cash)]

    def withdraw_lending(self, amount, for_trade):
        withdrawal = [action('LENDING', 'withdraw', amount_in_notional=amount)]
        free_cash = amount - SWITCH_COST
        if for_trade:
            return withdrawal + self.allocate(free_cash)
        return withdrawal + [action('SPOT', 'deposit', amount_in_notional=free_cash)]

    def exit_pair(self, spot, perp):
        closing = close_pair(spot, perp)
        if not self._params.lend_idle:
            return closing

        def spot_cash(strategy):
            return strategy.get_entity('SPOT').internal_state.cash

        def perp_cash(strategy):
            return strategy.get_entity('HEDGE').balance

        return closing + [
            action('LENDING', 'deposit', amount_in_notional=lambda s: spot_cash(s) + perp_cash(s) - SWITCH_COST),
            action('SPOT', 'withdraw', amount_in_notional=spot_cash),
            action('HEDGE', 'withdraw', amount_in_notional=perp_cash),
        ]

    def enter(self, notional, spot_price):
        quantity = notional * (1 - self.spot_cost) / spot_price
        return [action('SPOT', 'buy', amount_in_notional=notional),
                action('HEDGE', 'open_position', amount_in_product=-quantity)]


class FractalReference(BasisTradingStrategy):
    """Reuse upstream leverage-band rules on the same assets, prices and budget."""
    def set_up(self):
        register_pair(self, SPOT_FEE + SLIPPAGE, PERP_FEE + SLIPPAGE)
        self.liquidations = 0
        self.margin_exits = 0
        self.disabled = False
        super().set_up()

    def predict(self):
        spot = self.get_entity('SPOT')
        perp = self.get_entity('HEDGE')
        if spot.internal_state.amount and perp.size == 0:
            self.liquidations += 1
            self.disabled = True
        if self.disabled or spot.global_state.final:
            return close_pair(spot, perp)
        return super().predict()


def reference_strategy():
    return FractalReference(params=BasisTradingStrategyHyperparams(
        MIN_LEVERAGE=0.40, TARGET_LEVERAGE=SPOT_SHARE / (1 - SPOT_SHARE),
        MAX_LEVERAGE=1.60, INITIAL_BALANCE=INITIAL,
    ))


@dataclass
class LendParams(BaseStrategyParams):
    principal: float = INITIAL


class AaveBenchmark(BaseStrategy[LendParams]):
    def set_up(self):
        self.register_entity(NamedEntity('LENDING', SimpleLendingEntity()))
        self.funded = False

    def predict(self):
        if self.funded:
            return []
        self.funded = True
        return [action('LENDING', 'deposit', amount_in_notional=self._params.principal - LENDING_GAS)]
