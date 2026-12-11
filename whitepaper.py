"""Build the five-page Russian whitepaper from the frozen backtest outputs."""
import argparse
import json
import os
from pathlib import Path

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / 'results'
OUTPUT = ROOT / 'Project_Blockchain_Novikov_Artur.pdf'
FONT = Path(os.environ.get('DEFI_FONT_DIR', '/usr/share/fonts/truetype/dejavu'))
INK = colors.HexColor('#152D3A')
MUTED = colors.HexColor('#526679')
ACCENT = colors.HexColor('#056A73')
LINE = colors.HexColor('#D8E3E6')
PALE = colors.HexColor('#EAF4F4')
W = A4[0] - 96
pdfmetrics.registerFont(TTFont('DejaVu', str(FONT / 'DejaVuSans.ttf')))
pdfmetrics.registerFont(TTFont('DejaVuBold', str(FONT / 'DejaVuSans-Bold.ttf')))
pdfmetrics.registerFontFamily('DejaVu', normal='DejaVu', bold='DejaVuBold',
                               italic='DejaVu', boldItalic='DejaVuBold')
STYLES = {
    'title': ParagraphStyle('Title', fontName='DejaVuBold', fontSize=31, leading=37,
                            textColor=INK, spaceAfter=15),
    'section': ParagraphStyle('Section', fontName='DejaVuBold', fontSize=23, leading=28,
                              textColor=INK, spaceAfter=17),
    'label': ParagraphStyle('Label', fontName='DejaVuBold', fontSize=9, leading=12,
                            textColor=ACCENT, spaceAfter=7),
    'heading': ParagraphStyle('Heading', fontName='DejaVuBold', fontSize=13, leading=16,
                              textColor=INK, spaceBefore=11, spaceAfter=6),
    'body': ParagraphStyle('Body', fontName='DejaVu', fontSize=10, leading=15,
                           textColor=INK, spaceAfter=9, alignment=TA_LEFT),
    'small': ParagraphStyle('Small', fontName='DejaVu', fontSize=8.3, leading=12,
                            textColor=MUTED, spaceAfter=6),
    'formula': ParagraphStyle('Formula', fontName='DejaVu', fontSize=10.4, leading=16,
                              textColor=ACCENT, leftIndent=12, spaceAfter=8),
    'cell': ParagraphStyle('Cell', fontName='DejaVu', fontSize=8.5, leading=12, textColor=INK),
    'cell_head': ParagraphStyle('Cell Head', fontName='DejaVuBold', fontSize=8.0, leading=11,
                                textColor=colors.white),
}
items = []


def para(value, style='body'):
    items.append(Paragraph(value, STYLES[style]))


def heading(value):
    para(value, 'heading')


def table(header, rows, widths, padding=7):
    values = [[Paragraph(str(value), STYLES['cell_head']) for value in header]]
    values += [[Paragraph(str(value), STYLES['cell']) for value in row] for row in rows]
    grid = Table(values, colWidths=widths, hAlign='LEFT', repeatRows=1)
    grid.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), ACCENT),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [PALE, colors.white]),
        ('LINEBELOW', (0, -1), (-1, -1), 0.6, LINE),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 7),
        ('TOPPADDING', (0, 0), (-1, -1), padding),
        ('BOTTOMPADDING', (0, 0), (-1, -1), padding),
    ]))
    items.extend([grid, Spacer(1, 9)])


def figure(filename, height, caption):
    items.extend([Image(str(RESULTS / filename), width=W - 7, height=height), Spacer(1, 4)])
    para(caption, 'small')


def page(title):
    items.append(PageBreak())
    para(title, 'section')


def footer(canvas, document):
    canvas.setAuthor('Новиков Артур')
    canvas.setTitle('ETH basis trading с размещением свободного капитала в Aave')
    canvas.setSubject('Project. DeFi Strategy')
    canvas.setStrokeColor(LINE)
    canvas.line(48, A4[1] - 47, A4[0] - 48, A4[1] - 47)
    canvas.line(48, 42, A4[0] - 48, 42)
    canvas.setFillColor(MUTED)
    canvas.setFont('DejaVu', 8)
    canvas.drawString(48, A4[1] - 38, 'PROJECT / DEFI STRATEGY')
    canvas.drawRightString(A4[0] - 48, A4[1] - 38, 'НОВИКОВ АРТУР')
    canvas.drawString(48, 28, 'ETHUSDT  /  AAVE V3 BASE')
    canvas.drawRightString(A4[0] - 48, 28, f'{document.page} / 5')


def num(value, decimals=2):
    if pd.isna(value):
        return '—'
    return f'{value:.{decimals}f}'.replace('.', ',').replace('-', '−')


def pct(value, decimals=2):
    return f'{num(value * 100, decimals)} %'


def main():
    global RESULTS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=RESULTS)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    opts = parser.parse_args()
    RESULTS = opts.results.resolve()
    items.clear()
    m = pd.read_csv(RESULTS / "test_metrics.csv").set_index("strategy")
    cal = pd.read_csv(RESULTS / "calibration.csv").iloc[0]
    s = json.loads((RESULTS / "summary.json").read_text())
    shocks = pd.read_csv(RESULTS / "scenarios.csv").pivot(
        index="scenario", columns="strategy", values="net_pnl",
    )
    folds = pd.read_csv(RESULTS / "expanding_folds.csv").pivot(
        index="fold", columns="strategy", values="net_pnl",
    )
    cash = pd.read_csv(RESULTS / "cash_control.csv").iloc[0]
    a, st, fr, op, av = (m.loc[key] for key in
                        ("Adaptive", "Static", "Fractal bands", "Opportunity", "Aave V3 USDC"))

    para("ИССЛЕДОВАТЕЛЬСКИЙ ОТЧЁТ  /  ДЕКАБРЬ 2026", "label")
    para("ETH basis trading<br/>и доходность Aave", "title")
    para("Новиков Артур · Binance ETHUSDT / Aave V3 Base · начальный капитал 10 000 USDT",
         "small")
    heading("Аннотация")
    para(f"Может ли хеджированный ETH-портфель заработать больше депозита USDC после "
         f"комиссий и переводов? На периоде 1 июля – 21 ноября 2026 г. исходный гибрид "
         f"(V1) заработал <b>{num(a.net_pnl)} USDT</b>, статический хедж — "
         f"<b>{num(st.net_pnl)} USDT</b>, а пассивный Aave — <b>{num(av.net_pnl)} USDT</b>. "
         f"Во второй версии (V2) вход требует, чтобы ожидаемый funding покрыл ставку Aave "
         f"и полный цикл издержек. Такой возможности в исходном тесте не возникло. "
         f"V2 осталась в Aave и заработала <b>{num(op.net_pnl)} USDT</b> с учётом "
         f"ввода и вывода капитала из гибридного портфеля.")
    heading("Гипотеза и источник дохода")
    para("При положительном funding длинная сторона перпа платит короткой. Покупка "
         "такого же количества ETH на споте нейтрализует общую ETH-дельту в модели, "
         "сохраняя риск изменения базиса и величины funding [1, 2]. Номинал шорта "
         "составляет лишь часть бюджета, поэтому его funding нужно сопоставлять с "
         "доходностью Aave на весь свободный капитал.")
    heading("Две версии стратегии")
    table(["Политика", "Правило выбора"], [
        ("V1 · порог funding", "Сигнал на основе предыдущих выплат funding и волатильности ETH. "
         "При выходе капитал возвращается в Aave."),
        ("V2 · порог Aave", "Оцениваем funding на весь бюджет. Открываем пару только выше "
         "ставки Aave и издержек, приведённых к годовому горизонту."),
    ], [138, W - 138])
    para("Сопоставимые базы используют одинаковый начальный бюджет. Статическая пара "
         "держит фиксированные объёмы. Правило Fractal поддерживает диапазон плеча [3]. "
         "Пассивный Aave начисляет базовую ставку USDC целиком [4, 5]. Оригинальный "
         "пример Fractal на BTC дал +2,66 % за 01.01–15.02.2024. Для прямого сравнения "
         "его правило повторно рассчитано на ETH в нашем окне и по нашим издержкам.")

    page("Модель и подготовка данных")
    heading("Как меняется стоимость портфеля")
    para("Пусть S — цена спота, F — торговая цена перпа, M — его mark price, f — ставка "
         "funding, q — объём в каждой ноге, L — депозит Aave, a — известная годовая APY. "
         "При отсутствии расчёта funding f = 0. При нормальном закрытии:")
    para("ΔNAVₜ = qₜ₋₁(ΔSₜ − ΔFₜ) + qₜ₋₁Mₜfₜ +<br/>"
         "Lₜ₋₁[(1 + aₜ)<super>1/8760</super> − 1] − Cₜ.", "formula")
    para("В C входят биржевые комиссии, проскальзывание, gas и переводы. Когда "
         "ликвидируется шорт, разница между оценкой его счёта и нулём дополнительно "
         "отражается в PnL. Спот тогда закрывается, повторный вход прекращается.")
    heading("Правила входа и выхода")
    para("Сигнал gₜ(d) = (365/d) × сумма ставок за d полных предшествующих суток по "
         "часовой сетке. При входе 45 % бюджета уходит в спот, 55 % — в обеспечение "
         "шорта. Количество ETH в короткой ноге равно объёму после комиссии спота. "
         "V1 проверяет вход по g и лимиту σ. На выход порог g ниже на 4 п.п. Повышение "
         "σ сверх лимита также закрывает позицию.")
    para("V2 открывает пару, если 0,45g ≥ a + (365/30) × C<sub>цикл</sub>/NAV и "
         "σ ≤ 95 % годовых. C<sub>цикл</sub> — две стороны торговых издержек обеих ног "
         "и два перехода между Binance и Aave. В расчёте g используется 14 дней. "
         "Выход при 0,45g − a &lt; −1,5 п.п. или превышении лимита σ. "
         "30 дней — горизонт, на который распределяются издержки.")
    heading("Источники и обработка")
    table(["Ряд данных", "Использование"], [
        ("ETHUSDT, Binance [2, 6]", "8 544 часа, 01.12.2025–21.11.2026. Свели spot, perp и mark "
         "по UTC. День 29.06 в mark восстановлен из дневного архива. Funding округлён "
         "к часу с поправкой до 26 мс."),
        ("ETH/USD, CoinGecko [7]", "Из приложенного EDA. Берём точки 00:00 UTC. "
         "σ — стандартное отклонение 14 дневных лог-доходностей × √365. "
         "Цена текущего дня входит в сигнал только со следующих суток."),
        ("Base USDC, Aave [4, 5, 8]", f"DeFiLlama apyBase без наград. Для начисления используем "
         f"снимок, известный в начале часа. Максимальный возраст на тесте "
         f"{num(s['maximum_aave_snapshot_age_hours'], 1)} ч. Дневной снимок Dune 15.11: "
         f"4,69 % против 4,88 % у DeFiLlama в тот же день."),
    ], [148, W - 148], padding=5)
    para("Проверены часовая непрерывность, положительность котировок, календарь funding "
         "и хеши исходных файлов. Из подготовленного файла Binance временной ряд "
         "можно повторно получить скриптами загрузки и нормализации.", "small")

    page("Калибровка и исполнение")
    heading("Исторический протокол")
    table(["Событие", "Допущение"], [
        ("Каждый час", "Переоценка и начисления на старую позицию перед сделками. Оценка NAV "
         "и исполнение по торговой цене часа открытия. Funding и маржа по архивной mark price."),
        ("Сигнал и закрытие", "Плановый пересмотр в 01:00 UTC, принудительный выход при "
         "mark-плече ≥ 4 ежечасно. В последнем часу портфели закрываются."),
        ("Пара ETH", "10 б.п. комиссии спота, 5 б.п. перпа, плюс 1 б.п. проскальзывания "
         "на каждую ногу и сторону. Размер каждой комиссии определяется исполненным номиналом."),
        ("Aave и переводы", "Для гибрида 2 USDT gas и 2 USDT перевод/конвертация на "
         "одно направление. Пассивный депозит платит только gas. Паритет USDT/USDC. "
         "В базовом прогоне капитал доступен сразу."),
        ("Маржа", "Если equity шорта по mark ≤ 5 % его номинала, баланс шорта списывается "
         "по модели Fractal. Проверяется часовой срез. Пиковое плечо фиксируется до и после сделок."),
    ], [125, W - 125], padding=5)
    heading("Хронология калибровки")
    para(f"Прогрев до 22.12.2025. V1 подбиралась по 22.12.2025–30.06.2026. Перебраны "
         f"3, 7 и 14 дней для g, пороги 0, 2 и 4 % годовых, фильтр волатильности "
         f"выключен или равен 80-му перцентилю. Максимизируется доходность за период "
         f"минус максимальная просадка. При равенстве предпочтителен меньший оборот. "
         f"Выбраны <b>{s['lookback_days']} дней, вход {pct(s['entry_annual_carry'], 0)}, "
         f"выход {pct(s['exit_annual_carry'], 0)}, σ ≤ {pct(s['vol_limit'])}</b>. "
         f"На калибровке PnL составил {num(cal.net_pnl)} USDT.")
    para("Результаты V1 с июля по ноябрь получены с замороженными параметрами. "
         "Дополнительно выполнены отдельные прогоны на апреле, мае и июне, каждый "
         "со своей калибровкой только на предыдущих месяцах. V2 добавлена после "
         "исследования V1. Сравнение V2 на той же истории носит исследовательский "
         "характер, отдельного нового периода пока нет.")
    heading("Проверка расчёта")
    para(f"Операции выполняет fractal-defi 1.4.0. Почасовой журнал PnL независимо "
         f"объясняет NAV разложением на funding, базис, проценты и затраты. "
         f"Максимальное абсолютное расхождение в базовом сравнении "
         f"{s['max_reconciliation_error']:.2e} USDT. Сокращённая запись состояний "
         f"проверена повторным запуском через стандартный Fractal.run. Тесты "
         f"раздельно проверяют расчёты процентов, доступность сигналов, расходы, "
         f"ликвидацию и выход по плечу.", "small")

    page("Результаты на основном тесте")
    labels = ["Гибрид V1", "Статический", "Fractal", "Порог Aave V2", "Пассивный Aave"]
    rows = [a, st, fr, op, av]
    table(["Стратегия", "PnL, USDT", "За тест", "Годовых", "Sharpe", "Макс. просадка"], [
        (label, num(row.net_pnl), pct(row.total_return), pct(row.annual_return),
         num(row.sharpe), pct(row.max_drawdown, 3)) for label, row in zip(labels, rows, strict=True)
    ], [113, 73, 68, 72, 54, W - 380], padding=4)
    para("144 календарных дня. Годовая доходность геометрическая. Sharpe по дневным "
         "доходностям с нулевой контрольной ставкой. Гладкое начисление процентов "
         "завышает его для Aave, поскольку модель не включает дефолты и депег.", "small")
    figure("equity.png", 220, "Рис. 1. NAV и просадка от максимума. Пунктир V2 показывает "
           "депозитный режим стратегии в течение всего теста.")
    table(["Разложение PnL, USDT", "V1", "Статический", "Fractal", "V2", "Aave"], [
        (label, *[num(row[key]) for row in rows])
        for key, label in (("funding", "Funding"), ("basis_pnl", "Изменение базиса"),
                           ("interest", "Проценты"), ("commissions", "Комиссии"),
                           ("slippage", "Проскальзывание"), ("gas", "Gas"),
                           ("transfer_cost", "Переводы"))
    ], [113, 70, 78, 75, 75, W - 411], padding=3)
    para(f"V1 держала пару {pct(a.exposure, 1)} времени. Пиковое плечо снизилось "
         f"с {num(st.peak_leverage)}× у статической пары до {num(a.peak_leverage)}×, "
         f"но оборот вырос с {num(st.turnover)}× до {num(a.turnover)}× начального капитала. "
         f"Средняя дневная потеря в нижних 5 % доходностей составила "
         f"{pct(a.expected_shortfall95_daily, 3)} у V1 и "
         f"{pct(st.expected_shortfall95_daily, 3)} у статической пары.", "small")

    page("Устойчивость и вывод")
    figure("robustness.png", 152, "Рис. 2. Слева — 14-дневный funding на весь капитал и порог V2. "
           "Справа — чистый PnL при изменении комиссии и проскальзывания.")
    selected = [
        ("Trading costs ×2", "Торговые издержки ×2"),
        ("Transfer costs ×3", "Переходы ×3"),
        ("Execution +6 h", "Исполнение через 6 ч"),
        ("Funding ×0.5", "Funding ×0,5"),
        ("Funding ×2", "Funding ×2"),
        ("Aave APY −2 pp", "APY Aave −2 п.п."),
    ]
    table(["Сценарий, PnL в USDT", "V1", "Статический", "V2", "Aave"],
          [(title, *[num(shocks.loc[key, col]) for col in ("Adaptive", "Static", "Opportunity", "Aave V3 USDC")])
           for key, title in selected], [172, 82, 84, 81, W - 419], padding=3)
    low, high = s["paired_active_minus_static_ci95_annualized"]
    para(f"Максимум ожидаемого funding V2 на весь капитал — "
         f"{pct(s['opportunity_max_annual_funding_on_capital'])} годовых. "
         f"Минимальный порог входа — {pct(s['opportunity_min_annual_hurdle'])}. "
         f"При удвоении funding V2 открыла пару, но всё равно уступила пассивному депозиту. "
         f"Контроль V1 с деньгами вне позиции вместо Aave дал {num(cash.net_pnl)} USDT. "
         f"При утроении затрат на переходы доходность V1 стала отрицательной.")
    wins = int((folds.Adaptive > folds.Static).sum())
    para(f"В дополнительных помесячных окнах V1 обошла статическую пару в {wins} из "
         f"{len(folds)} месяцев. На основном тесте 95 %-й блочный bootstrap-интервал "
         f"разницы «V1 минус статический» составил {num(low * 100)}…{num(high * 100)} п.п. "
         f"годовых при блоке 7 дней. Блоки 3 и 14 дней сохранили знак. "
         f"Более редкий вход в этой выборке обеспечил меньшую экспозицию к шорту, "
         f"но сам по себе не создал премии к Aave.", "small")
    para("Часовой шаг не учитывает внутрисвечную ликвидацию, очередь заявок и задержку "
         "фактического перевода. Сценарий +6 ч переносит исполнение по тому же сигналу. "
         "Результаты также зависят от паритета стейблкоинов и доступности вывода.", "small")
    heading("Источники и воспроизведение")
    para('[1] <link href="https://doi.org/10.3386/w32936">Ackerer et al., Perpetual Futures Pricing.</link> '
         '[2] <link href="https://www.binance.com/en/support/faq/detail/360033525031">Binance Funding Rates.</link> '
         '[3] <link href="https://github.com/Logarithm-Labs/fractal-defi/tree/v1.4.0/examples/basis">Fractal, basis example.</link> '
         '[4] <link href="https://aave.com/help/supplying/supply-tokens">Aave Supply.</link> '
         '[5] <link href="https://yields.llama.fi/chart/7e0661bf-8cf3-45e6-9424-31916d4c7b84">DeFiLlama APY.</link> '
         '[6] <link href="https://github.com/binance/binance-public-data">Binance Vision.</link> '
         '[7] <link href="https://docs.coingecko.com/reference/coins-id-market-chart">CoinGecko.</link> '
         '[8] Приложенный Aave EDA, снимок Dune. '
         '<link href="https://github.com/Archibald02/project-blockchain-eth-basis"><b>Код, данные, CSV и журнал.</b></link>',
         "small")

    opts.output.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(opts.output), pagesize=A4, leftMargin=48, rightMargin=48,
                            topMargin=64, bottomMargin=52, invariant=1)
    doc.build(items, onFirstPage=footer, onLaterPages=footer)
    if doc.page != 5:
        raise ValueError(f"Whitepaper has {doc.page} pages; expected 5")


if __name__ == "__main__":
    main()
