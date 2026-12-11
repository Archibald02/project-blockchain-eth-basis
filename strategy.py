"""Trading policies and Fractal entities for the ETH funding study."""
from dataclasses import dataclass
from math import isfinite

from fractal.core.base import Action, ActionToTake, BaseStrategy, BaseStrategyParams, NamedEntity
from fractal.core.entities import (
    SimpleLendingEntity, SimplePerpEntity, SimplePerpGlobalState, SimpleSpotExchange,
    SimpleSpotExchangeGlobalState,
)
from fractal.strategies.basis_trading_strategy import (
    BasisTradingStrategy, BasisTradingStrategyHyperparams,
)

INITIAL = 10_000.0
SPOT_SHARE = 0.45
SPOT_FEE = 0.0010
PERP_FEE = 0.0005
SLIPPAGE = 0.0001
LENDING_GAS = 2.0
TRANSFER_COST = 2.0
SWITCH_COST = LENDING_GAS + TRANSFER_COST
SIM_MAX_LEVERAGE = 20.0


@dataclass
class SpotState(SimpleSpotExchangeGlobalState):
    carry: float = 0.0
    vol: float = 0.0
    aave_apy: float = 0.0
    review: bool = False
    final: bool = False

    @property
    def price(self):
        # The upstream leverage-band strategy reads the spot price from this field.
        return self.close


@dataclass
class PerpState(SimplePerpGlobalState):
    # The inherited field is the trade price used for fills and trade-valued NAV.
    exchange_mark: float = 0.0


class MarkRiskPerp(SimplePerpEntity):
    """Keep execution prices distinct from the exchange mark used for margin."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.liquidated = False
        self.liquidation_adjustment = 0.0
        self.pre_trade_leverage = 0.0

    @property
    def mark_equity(self):
        state = self.global_state
        return self.balance + self.size * (state.exchange_mark - state.mark_price)

    @property
    def mark_leverage(self):
        if not self.size:
            return 0.0
        if self.mark_equity <= 0:
            return float("inf")
        return abs(self.size) * self.global_state.exchange_mark / self.mark_equity

    def update_state(self, state: PerpState) -> None:
        self._global_state = state
        self.liquidated = False
        self.liquidation_adjustment = 0.0
        self.internal_state.collateral -= self.size * state.exchange_mark * state.funding_rate
        self.pre_trade_leverage = self.mark_leverage
        maintenance = abs(self.size) * state.exchange_mark / self.max_leverage
        if self.size and self.mark_equity <= maintenance:
            # Removing trade-valued account equity closes the limited-liability ledger.
            self.liquidation_adjustment = -self.balance
            self.liquidated = True
            self._wipe()


def action(entity, verb, **args):
    return ActionToTake(entity, Action(verb, args))


def close_pair(spot, perp):
    actions = []
    if perp.size:
        actions.append(action("HEDGE", "open_position", amount_in_product=-perp.size))
    if spot.internal_state.amount:
        actions.append(action("SPOT", "sell", amount_in_product=spot.internal_state.amount))
    return actions


def register_pair(strategy, spot_cost, perp_cost):
    strategy.register_entity(NamedEntity("LENDING", SimpleLendingEntity()))
    strategy.register_entity(NamedEntity("SPOT", SimpleSpotExchange(trading_fee=spot_cost)))
    strategy.register_entity(NamedEntity(
        "HEDGE", MarkRiskPerp(trading_fee=perp_cost, max_leverage=SIM_MAX_LEVERAGE),
    ))


@dataclass
class CarryParams(BaseStrategyParams):
    mode: str = "adaptive"
    entry: float = 0.02
    exit_spread: float = 0.04
    vol_limit: float = float("inf")
    stop_leverage: float = 4.0
    cost_multiple: float = 1.0
    lend_idle: bool = True
    initial: float = INITIAL
    spot_share: float = SPOT_SHARE
    transfer_multiple: float = 1.0
    expected_holding_days: int = 30

    @property
    def switch_cost(self):
        return SWITCH_COST * self.transfer_multiple

    def __post_init__(self):
        if self.mode not in {"adaptive", "static", "opportunity"}:
            raise ValueError(f"Unknown carry mode: {self.mode}")
        if not 0 < self.spot_share < 0.85 or not isfinite(self.initial) or self.initial <= 0:
            raise ValueError("Invalid principal or spot allocation")
        if (
            not isfinite(self.cost_multiple) or not 0 <= self.cost_multiple <= 20
            or not isfinite(self.transfer_multiple) or self.transfer_multiple < 0
            or self.expected_holding_days <= 0 or not isfinite(self.stop_leverage) or self.stop_leverage <= 0
            or not isfinite(self.entry) or not isfinite(self.exit_spread) or self.exit_spread < 0
            or not self.vol_limit > 0
        ):
            raise ValueError("Invalid costs, horizon or stop leverage")
        if self.mode != "static" and self.lend_idle and self.initial <= 2 * self.switch_cost:
            raise ValueError("Principal cannot cover both lending transitions")


class CarryStrategy(BaseStrategy[CarryParams]):
    def set_up(self):
        params = self._params
        self.spot_cost = params.cost_multiple * (SPOT_FEE + SLIPPAGE)
        self.perp_cost = params.cost_multiple * (PERP_FEE + SLIPPAGE)
        register_pair(self, self.spot_cost, self.perp_cost)
        self.started = False
        self.liquidations = 0
        self.margin_exits = 0
        self.disabled = False

    def predict(self):
        spot = self.get_entity("SPOT")
        perp = self.get_entity("HEDGE")
        lending = self.get_entity("LENDING")
        state = spot.global_state
        held = spot.internal_state.amount > 0
        if perp.liquidated:
            self.liquidations += 1
            self.disabled = True
            return close_pair(spot, perp)
        if state.final:
            if lending.balance > 0:
                return self.withdraw_lending(lending.balance, for_trade=False)
            return close_pair(spot, perp)
        if not self.started:
            self.started = True
            return self.seed()
        if self.disabled or self._params.mode == "static":
            return []
        if held and perp.mark_leverage >= self._params.stop_leverage:
            self.margin_exits += 1
            return self.exit_pair(spot, perp)
        if not state.review or not (isfinite(state.carry) and isfinite(state.vol)):
            return []

        equity = spot.balance + perp.balance + lending.balance
        enter, leave = self.review(state, equity)
        if held:
            return self.exit_pair(spot, perp) if leave else []
        return self.open_pair(spot, perp, lending) if enter else []

    def seed(self):
        params = self._params
        if params.mode == "static":
            return self.allocate(params.initial) + self.enter(params.initial * params.spot_share)
        if params.lend_idle:
            return [action("LENDING", "deposit", amount_in_notional=params.initial - params.switch_cost)]
        return self.allocate(params.initial)

    def review(self, state, equity):
        params = self._params
        acceptable_vol = state.vol <= params.vol_limit
        if params.mode == "opportunity":
            # Funding is quoted per unit of futures notional. Aave earns on the whole budget.
            expected_premium = params.spot_share * state.carry - state.aave_apy
            transfer = 2 * params.switch_cost if params.lend_idle else 0.0
            trade = equity * params.spot_share * 2 * (self.spot_cost + self.perp_cost)
            hurdle = (trade + transfer) / max(equity, 1e-9) * (365 / params.expected_holding_days)
            return (acceptable_vol and expected_premium >= hurdle + params.entry,
                    not acceptable_vol or expected_premium < -params.exit_spread)
        return (acceptable_vol and state.carry >= params.entry,
                not acceptable_vol or state.carry < params.entry - params.exit_spread)

    def open_pair(self, spot, perp, lending):
        params = self._params
        if params.lend_idle:
            # Preserve enough capital for a future transfer back to idle.
            if lending.balance <= 2 * params.switch_cost:
                return []
            budget = lending.balance - params.switch_cost
            return self.withdraw_lending(lending.balance, for_trade=True) + self.enter(
                budget * params.spot_share,
            )
        target = (spot.balance + perp.balance) * params.spot_share
        transfer = target - spot.internal_state.cash
        if transfer == 0:
            return self.enter(target)
        sender, receiver = ("HEDGE", "SPOT") if transfer > 0 else ("SPOT", "HEDGE")
        return [
            action(sender, "withdraw", amount_in_notional=abs(transfer)),
            action(receiver, "deposit", amount_in_notional=abs(transfer)),
            *self.enter(target),
        ]

    def allocate(self, total):
        spot_cash = total * self._params.spot_share
        return [action("SPOT", "deposit", amount_in_notional=spot_cash),
                action("HEDGE", "deposit", amount_in_notional=total - spot_cash)]

    def withdraw_lending(self, amount, for_trade):
        free_cash = max(0.0, amount - self._params.switch_cost)
        withdrawal = action("LENDING", "withdraw", amount_in_notional=amount)
        if for_trade:
            return [withdrawal, *self.allocate(free_cash)]
        return [withdrawal, action("SPOT", "deposit", amount_in_notional=free_cash)]

    def exit_pair(self, spot, perp):
        closing = close_pair(spot, perp)
        params = self._params
        if not params.lend_idle:
            return closing
        estimated_cash = spot.balance + perp.balance
        estimated_fees = (spot.internal_state.amount * spot.current_price * self.spot_cost
                          + abs(perp.size) * perp.global_state.mark_price * self.perp_cost)
        if (estimated_cash <= estimated_fees + 2 * params.switch_cost
                or perp.balance < abs(perp.size) * perp.global_state.mark_price * self.perp_cost):
            self.disabled = True
            return closing

        def spot_cash(strategy):
            return strategy.get_entity("SPOT").internal_state.cash

        def perp_cash(strategy):
            return strategy.get_entity("HEDGE").balance

        return closing + [
            action("LENDING", "deposit",
                   amount_in_notional=lambda s: spot_cash(s) + perp_cash(s) - params.switch_cost),
            action("SPOT", "withdraw", amount_in_notional=spot_cash),
            action("HEDGE", "withdraw", amount_in_notional=perp_cash),
        ]

    def enter(self, target):
        def cash_to_spend(strategy):
            return min(target, strategy.get_entity("SPOT").internal_state.cash)

        def hedge_size(strategy):
            return -strategy.get_entity("SPOT").internal_state.amount

        return [action("SPOT", "buy", amount_in_notional=cash_to_spend),
                action("HEDGE", "open_position", amount_in_product=hedge_size)]


class FractalReference(BasisTradingStrategy):
    """Replay the upstream leverage-band rule on the same prices and budget."""

    def set_up(self):
        register_pair(self, SPOT_FEE + SLIPPAGE, PERP_FEE + SLIPPAGE)
        self.liquidations = 0
        self.margin_exits = 0
        self.disabled = False
        super().set_up()

    def predict(self):
        spot = self.get_entity("SPOT")
        perp = self.get_entity("HEDGE")
        if perp.liquidated:
            self.liquidations += 1
            self.disabled = True
        if self.disabled or spot.global_state.final:
            return close_pair(spot, perp)
        return super().predict()


def reference_strategy(initial=INITIAL):
    return FractalReference(params=BasisTradingStrategyHyperparams(
        MIN_LEVERAGE=0.40, TARGET_LEVERAGE=SPOT_SHARE / (1 - SPOT_SHARE),
        MAX_LEVERAGE=1.60, INITIAL_BALANCE=initial,
    ))


@dataclass
class LendParams(BaseStrategyParams):
    principal: float = INITIAL


class AaveBenchmark(BaseStrategy[LendParams]):
    def set_up(self):
        self.register_entity(NamedEntity("LENDING", SimpleLendingEntity()))
        self.funded = False

    def predict(self):
        if self.funded:
            return []
        self.funded = True
        return [action("LENDING", "deposit", amount_in_notional=self._params.principal - LENDING_GAS)]
