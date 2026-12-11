"""Sensitivity with explicit capital in transit between a venue and Aave."""
from datetime import timedelta

from strategy import CarryStrategy, action, close_pair


class TransitCarryStrategy(CarryStrategy):
    """Keep cash idle and bar re-entry until a queued transfer settles."""

    def __init__(self, params, delay_hours, end):
        if delay_hours <= 0:
            raise ValueError("Use the original strategy for instant transfers")
        self.delay = timedelta(hours=delay_hours)
        self.end = end
        self.arrival = None
        self.destination = None
        self.in_transit = False
        super().__init__(params=params)

    def step(self, observation):
        self.clock = observation.timestamp
        super().step(observation)

    def queue(self, destination):
        self.destination = destination
        self.arrival = self.clock + self.delay
        self.in_transit = True

    def seed(self):
        self.queue("aave")
        return [action("SPOT", "deposit", amount_in_notional=self._params.initial)]

    def open_pair(self, spot, perp, lending):
        if lending.balance <= 2 * self._params.switch_cost or self.clock + self.delay >= self.end:
            return []
        self.queue("perp")
        return self.withdraw_lending(lending.balance, for_trade=False)

    def exit_pair(self, spot, perp):
        if self.clock + self.delay < self.end:
            self.queue("aave")
        return close_pair(spot, perp)

    def predict(self):
        spot = self.get_entity("SPOT")
        perp = self.get_entity("HEDGE")
        lending = self.get_entity("LENDING")
        if self.in_transit:
            if self.clock < self.arrival:
                return []
            self.in_transit = False
            if self.destination == "aave":
                return self.deposit_lending(spot, perp)
            if self.destination == "cash" or self.clock >= self.end:
                return []
            # The trading signal was fixed when the withdrawal was requested.
            equity = spot.internal_state.cash + perp.balance
            spot_target = equity * self._params.spot_share
            transfer = spot.internal_state.cash - spot_target
            if transfer < 0:
                raise ValueError("Unexpected split of transferred funds")
            return [
                action("SPOT", "withdraw", amount_in_notional=transfer),
                action("HEDGE", "deposit", amount_in_notional=transfer),
                *self.enter(spot_target),
            ]
        if lending.balance > 0 and self.clock >= self.end - self.delay:
            self.queue("cash")
            return self.withdraw_lending(lending.balance, for_trade=False)
        return super().predict()

    def deposit_lending(self, spot, perp):
        spot_cash = spot.internal_state.cash
        perp_cash = perp.balance
        budget = spot_cash + perp_cash
        if self.clock >= self.end - self.delay or budget <= 2 * self._params.switch_cost:
            self.disabled = True
            return []
        return [
            action("SPOT", "withdraw", amount_in_notional=spot_cash),
            action("HEDGE", "withdraw", amount_in_notional=perp_cash),
            action("LENDING", "deposit", amount_in_notional=budget - self._params.switch_cost),
        ]
