"""Build the three-page supplement from the frozen opportunity-study outputs."""
import argparse
from pathlib import Path

import pandas as pd
from reportlab.lib.pagesizes import A4
from reportlab.platypus import Image, SimpleDocTemplate, Spacer

import whitepaper as layout
from opportunities import OUTPUT, ROOT

FILENAME = "Blockchain_Funding_Study_Novikov_Artur.pdf"
NAME = {"mean14": "Среднее за 14 дней", "ewma7": "EWMA, полураспад 7 дней",
        "conservative14": "Среднее минус ошибка"}


def footer(canvas, document):
    canvas.setAuthor("Новиков Артур")
    canvas.setTitle("Когда funding окупает длинный спот и короткий перп")
    canvas.setStrokeColor(layout.LINE)
    canvas.line(48, A4[1] - 47, A4[0] - 48, A4[1] - 47)
    canvas.line(48, 42, A4[0] - 48, 42)
    canvas.setFillColor(layout.MUTED)
    canvas.setFont("DejaVu", 8)
    canvas.drawString(48, A4[1] - 38, "PROJECT / DEFI STRATEGY")
    canvas.drawRightString(A4[0] - 48, A4[1] - 38, "НОВИКОВ АРТУР")
    canvas.drawString(48, 28, "ДОПОЛНЕНИЕ  /  BINANCE И HYPERLIQUID")
    canvas.drawRightString(A4[0] - 48, 28, f"{document.page} / 3")


def figure(root, filename, height, caption):
    layout.items.extend([Image(str(root / filename), width=layout.W - 7, height=height), Spacer(1, 4)])
    layout.para(caption, "small")


def performance_rows(venue):
    return venue.loc[venue.risk_and_funding_price.eq("trade proxy")].pivot(
        index="strategy", columns="venue", values="net_pnl",
    )


def build(root, output):
    layout.items.clear()
    para, heading, table, page = layout.para, layout.heading, layout.table, layout.page
    num, pct, width = layout.num, layout.pct, layout.W
    bn = pd.read_csv(root / "signal_quality.csv")
    hl = pd.read_csv(root / "hyperliquid_signal_quality.csv")
    base = bn.loc[bn.forecast.eq("mean14")].set_index("holding_days")
    other = hl.loc[hl.forecast.eq("mean14")].set_index("holding_days")
    capacity = pd.read_csv(root / "capital_allocation.csv")
    venue = pd.read_csv(root / "venue_comparison.csv")
    net = performance_rows(venue)
    sums = int(base.candidates.sum())

    para("ИССЛЕДОВАТЕЛЬСКОЕ ДОПОЛНЕНИЕ  /  ДЕКАБРЬ 2026", "label")
    para("Когда funding окупает<br/>спот и короткий перп", "title")
    para("Новиков Артур · ETH · 1 июля – 10 декабря 2026 года", "small")
    heading("Пропускала ли V2 прибыльные входы")
    para(f"Для каждой даты проверяем, что произошло бы, если бы 10 000 USDT ушли "
         f"из Aave в хедж на 7, 14 или 30 дней. На каждой площадке завершились "
         f"<b>{sums} сценариев</b>. Ни один из них не принёс больше, чем оставить "
         f"капитал в Aave. На Hyperliquid лучший 30-дневный вход оказался "
         f"всего на <b>{num(-other.at[30, 'max_excess_pnl_all_candidates'])} USDT</b> "
         f"хуже депозита. На Binance разница была "
         f"{num(-base.at[30, 'max_excess_pnl_all_candidates'])} USDT.")
    table(["Срок", "Входов на площадку", "Выше Aave", "Лучший вход Binance", "Лучший вход Hyperliquid"], [
        (f"{days} дней", int(row.candidates), "0 / 0", num(row.max_excess_pnl_all_candidates),
         num(other.at[days, "max_excess_pnl_all_candidates"])) for days, row in base.iterrows()
    ], [66, 96, 73, 128, width - 363], padding=5)
    figure(root, "entry_outcomes.png", 155, "Рис. 1. Чистый результат гипотетического 30-дневного "
           "хеджа сверх Aave по дате входа. Нулевая линия означает безубыточность относительно депозита.")
    heading("Что входит в стоимость входа")
    para("Точка решения — 01:00 UTC. Капитал равен 10 000 USDT в Aave. Из результата "
         "хеджа вычитаются расходы на вывод из Aave и возврат в протокол, а также "
         "комиссии и проскальзывание на обеих ногах. Сценарии могут пересекаться, "
         "поэтому их PnL не складывается в портфель. В оценку входят только завершённые "
         "позиции. Самые поздние входы в каждом горизонте обрезаны датой 10 декабря.", "small")

    page("Прогнозы и распределение капитала")
    heading("Точность прогноза и сделки")
    para("Простое среднее за 14 дней сравнили с экспоненциально взвешенным средним "
         "с периодом полураспада 7 дней и с 14-дневным средним за вычетом одной стандартной "
         "ошибки. Все признаки сдвинуты до предыдущего часа. В начале месяца "
         "выбираем модель по избытку над Aave в уже закрытых сценариях. При равенстве "
         "берём модель с меньшей ошибкой по известным к тому моменту результатам.")
    table(["Прогноз", "Binance MAE, п.п.", "Hyperliquid MAE, п.п.", "Сделок за тест"], [
        (NAME[x.forecast], num(x.mae_annual_funding * 100),
         num(hl.loc[hl.holding_days.eq(30) & hl.forecast.eq(x.forecast), "mae_annual_funding"].iloc[0] * 100),
         "0 / 0")
        for x in bn.loc[bn.holding_days.eq(30)].itertuples(index=False)
    ], [165, 112, 124, width - 401], padding=4)
    para("MAE измеряется между прогнозом и средним фактическим funding за следующие "
         "30 дней, в годовом выражении. EWMA дала меньшую ошибку на обеих площадках. "
         "Все три прогнозных правила и помесячный выбор остановились на депозите. "
         "Преимущество в MAE поэтому не даёт наблюдаемой прибавки PnL.")
    heading("45 % спота как компромисс в этой выборке")
    table(["Спот / маржа", "Порог funding¹", "Статический PnL", "Пиковое плечо", "Ликвидации"], [
        (f"{row.spot_share:.0%} / {row.initial_margin_share:.0%}", pct(row.funding_hurdle_at_4pct),
         num(row.net_pnl), f"{num(row.peak_leverage)}×", int(row.liquidations))
        for row in capacity.loc[capacity.strategy.eq("Static")].itertuples(index=False)
    ], [110, 100, 99, 105, width - 414], padding=4)
    para("¹ На номинал шорта при APY Aave 4 % и 30 днях удержания. PnL указан в USDT. "
         "Плечо записано до и после исполнения, включая час ликвидации.", "small")
    figure(root, "capital_allocation.png", 142, "Рис. 2. При доле спота 60 % статический "
           "шорт нарушил поддерживающую маржу. У V1 в этом режиме был принудительный выход без ликвидации.")

    page("Перенос на Hyperliquid")
    heading("Сопоставимый тест двух площадок")
    para("На Binance использованы ETHUSDT spot и perpetual. На Hyperliquid — "
         "UETH/USDC spot и ETH perpetual. На обеих площадках совпадают 3 912 "
         "часов, капитал, правила стратегии и допущения о комиссиях. Сравнение "
         "использует часовые торговые цены как приближение цены для маржи и суммы "
         "funding. На Binance дополнительно считали контроль с доступной mark price.")
    table(["Стратегия", "Binance, USDT", "Hyperliquid, USDT"], [
        (label, num(net.loc[key, "Binance"]), num(net.loc[key, "Hyperliquid"]))
        for key, label in (("Static", "Статический хедж"), ("Adaptive", "Гибрид V1"),
                           ("Opportunity", "V2 с порогом Aave"), ("Aave V3 USDC", "Пассивный Aave"))
    ], [211, 140, width - 351], padding=5)
    heading("Почему статический хедж оказался прибыльнее")
    static = venue.loc[venue.strategy.eq("Static") & venue.risk_and_funding_price.eq("trade proxy")]
    table(["Компонент", "Binance, USDT", "Hyperliquid, USDT"], [
        (label, *[num(row[field]) for _, row in static.iterrows()])
        for field, label in (("funding", "Funding"), ("basis_pnl", "Изменение базиса"),
                             ("commissions", "Комиссии"), ("slippage", "Проскальзывание"))
    ], [211, 140, width - 351], padding=4)
    difference = net.loc["Static", "Hyperliquid"] - net.loc["Aave V3 USDC", "Hyperliquid"]
    para(f"На Hyperliquid статическая позиция за весь период опередила Aave на "
         f"<b>{num(difference)} USDT</b>. Это позиция на 163 календарных дня с одним "
         f"входом и одним выходом. Ни одно из проверенных 7-, 14- и 30-дневных "
         f"окон с переходом из Aave и обратно депозит не обошло.")
    para("Историческая цена оракула и mark Hyperliquid в использованной выгрузке "
         "отсутствуют. Сравнение показывает результат при общей модели цены и "
         "издержек. Реальные комиссии, глубина UETH/USDC, риск расхождения цен "
         "UETH и ETH и задержка межсетевого перевода способны изменить результат.", "small")
    heading("Источники и воспроизведение")
    para('<link href="https://hyperliquid.gitbook.io/Hyperliquid-docs/for-developers/api/info-endpoint">'
         'Hyperliquid Info API.</link> '
         '<link href="https://hyperliquid.gitbook.io/hyperliquid-docs/trading/funding">Правила funding.</link> '
         '<link href="https://hyperliquid.gitbook.io/hyperliquid-docs/trading/robust-price-indices">Mark и оракул.</link> '
         '<link href="https://github.com/binance/binance-public-data">Архив Binance.</link> '
         '<link href="https://github.com/Archibald02/project-blockchain-eth-basis/tree/main/results/opportunities">'
         '<b>Таблицы и датасет исследования.</b></link>', "small")

    doc = SimpleDocTemplate(str(output), pagesize=A4, leftMargin=48, rightMargin=48,
                            topMargin=64, bottomMargin=52, invariant=1)
    doc.build(layout.items, onFirstPage=footer, onLaterPages=footer)
    if doc.page != 3:
        raise ValueError(f"Expected three pages, got {doc.page}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=OUTPUT)
    parser.add_argument("--output", type=Path, default=ROOT / FILENAME)
    options = parser.parse_args()
    build(options.results, options.output)
