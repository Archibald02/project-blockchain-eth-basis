"""Build the five-page Russian whitepaper from the frozen backtest outputs."""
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
    m = pd.read_csv(RESULTS / 'test_metrics.csv').set_index('strategy')
    c = pd.read_csv(RESULTS / 'calibration.csv').iloc[0]
    s = json.loads((RESULTS / 'summary.json').read_text())
    scenarios = pd.read_csv(RESULTS / 'cost_sensitivity.csv')
    regimes = pd.read_csv(RESULTS / 'regimes.csv').set_index('regime')
    cash = pd.read_csv(RESULTS / 'cash_control.csv').iloc[0]
    a, st, fr, av = [m.loc[key] for key in ('Adaptive', 'Static', 'Fractal bands', 'Aave V3 USDC')]

    para('ИССЛЕДОВАТЕЛЬСКИЙ ОТЧЁТ  /  ДЕКАБРЬ 2026', 'label')
    para('ETH basis trading<br/>с размещением капитала в Aave', 'title')
    para('Новиков Артур · исторический бэктест · 10 000 USDT начального капитала', 'small')
    heading('Аннотация')
    para(f'Проверяется стратегия, которая держит длинную позицию в ETH и равный ей шорт '
         f'в бессрочном фьючерсе, когда фактический funding за прошедшие дни оправдывает вход. '
         f'В остальное время капитал размещается в Aave V3 USDC на Base. С 1 июля по 21 ноября '
         f'2026 года гибрид заработал <b>{num(a.net_pnl)} USDT</b>. Статическая пара принесла '
         f'<b>{num(st.net_pnl)} USDT</b>, а постоянный депозит Aave — <b>{num(av.net_pnl)} USDT</b>. '
         f'Депозит частично компенсировал пропущенные выплаты funding. Повторные сделки '
         f'и перевод капитала увеличили издержки, а максимальная просадка гибрида выросла '
         f'относительно обеих торговых баз.')
    heading('Задача и экономический механизм')
    para('Если funding положителен, держатели длинных фьючерсов платят держателям коротких '
         'позиций [1, 2]. Равные объёмы спота и шорта снимают общую ETH-дельту в модели, '
         'сохраняя чувствительность к изменению разницы цен между рынками. Funding может '
         'стать отрицательным. Доходность на весь капитал также ниже доходности на номинал '
         'шорта, поскольку часть капитала остаётся обеспечением.')
    heading('Что меняется относительно исходной модели')
    para('В примере Fractal позиция открыта постоянно, а объёмы пересчитываются при выходе '
         'плеча из диапазона [3]. Здесь позиция периодически закрывается, а режим выбирается '
         'по прошлому funding и волатильности. Вне позиции портфель получает ставку '
         'кредитования USDC [4, 5]. Гистерезис между входом и выходом снижает частоту '
         'переключений. Проверка состоит в том, компенсируют ли эти изменения стоимость '
         'повторного исполнения и упущенную доходность.')
    table(['Инструмент', 'Роль в портфеле'], [
        ('Binance ETHUSDT spot / perpetual', 'Спотовая покупка ETH и шорт с равным количеством ETH.'),
        ('Aave V3, USDC на Base', 'Депозит свободного капитала и самостоятельный бенчмарк.'),
        ('CoinGecko ETH/USD', 'Независимый дневной ряд для оценки волатильности.'),
    ], [182, W - 182])

    page('Модель и источники данных')
    heading('Позиция и сигнал')
    para('Обозначим Sₜ цену спота, Fₜ торговую цену перпа, Mₜ mark price, fₜ ставку funding, '
         'qₜ количество ETH в обеих ногах после действий и Lₜ остаток в Aave. '
         'Если на текущем шаге расчёта funding нет, fₜ = 0. Ставка aₜ — последняя известная '
         'годовая APY по USDC на старте интервала, а Cₜ включает все издержки на шаге.')
    para('ΔNAVₜ = qₜ₋₁[(Sₜ − Sₜ₋₁) − (Fₜ − Fₜ₋₁)] + qₜ₋₁Mₜ fₜ<br/>'
         '+ Lₜ₋₁[(1 + aₜ)<super>1/8760</super> − 1] − Cₜ.', 'formula')
    para('Годовой сигнал gₜ = (365 / d) × сумма фактических f за d прошлых дней. '
         'На 01:00 UTC открываем пару при gₜ ≥ порога входа и σₜ ≤ лимита, закрываем '
         'при gₜ &lt; порога выхода или превышении лимита волатильности. '
         'σₜ — стандартное отклонение 14 последних дневных лог-доходностей ETH/USD, '
         'умноженное на √365. Дневная цена доступна со следующих суток.')
    para('При открытии 45 % доступного капитала направляется в спот и 55 % — '
         'в обеспечение перпа. Объём шорта равен фактически полученному количеству ETH '
         'после торговых издержек. До выхода размеры ног постоянны. При плече шорта ≥ 4 '
         'закрываем пару на очередном часовом наблюдении. В плоском режиме весь доступный '
         'капитал размещается в Aave.')
    heading('Данные и очистка')
    table(['Ряд', 'Обработка и роль'], [
        ('Binance Vision [2, 6]', '8 544 почасовых наблюдения и 1 068 funding-событий, 01.12.2025–21.11.2026. '
         'Время UTC. Spot хранится в микросекундах. Funding округлён к часу с отклонением до 26 мс. '
         'Пропущенный день mark price взят из суточного архива.'),
        ('ETH/USD, CoinGecko [7]', 'Берём дневные наблюдения в 00:00 UTC из приложенного Aave EDA. '
         'Неполная внутридневная точка отброшена. Ряд используется только для сигнала риска.'),
        ('Aave V3 Base USDC [4, 5, 8]', 'Дневной apyBase без наград из DeFiLlama. Депозит начисляется '
         'почасово по последнему снимку, известному к началу часа. Снимок Dune на 15.11 даёт '
         '4,69 %, ближайший снимок DeFiLlama за эту дату — 4,88 %.'),
    ], [150, W - 150])
    para('Котировки сведены по UTC. В финальном часовом ряду отсутствуют пропуски и дубли. '
         'Ставка Aave в модели принимается постоянной до следующего снимка. Для каждого исходного '
         'архива Binance сохранена контрольная сумма SHA-256.', 'small')

    page('Протокол бэктеста')
    heading('Исполнение и издержки')
    para('Порядок на каждом часу: переоценка, выплата funding по позиции, существовавшей '
         'к моменту расчёта, затем сигналы и исполнение по архивным ценам открытия часа. '
         'Для денежного funding используется архивная mark price. Торговая цена перпа '
         'служит приближением для оценки маржи. В последний час позиции закрываются.')
    table(['Операция', 'Допущение'], [
        ('Спот / перп', 'Комиссия 10 / 5 б.п. на исполненный номинал. Проскальзывание 1 б.п. '
         'на каждую ногу и сторону сделки, учитывается как дополнительная стоимость.'),
        ('Переход Binance ↔ Aave', 'По 2 USDT на gas и 2 USDT на перевод и конвертацию '
         'на каждое направление. Обмен USDT/USDC по паритету; капитал доступен сразу.'),
        ('Отдельный депозит Aave', 'По 2 USDC на ввод и вывод. В benchmark капитал '
         'изначально доступен в USDC на Base.'),
        ('Маржа и ликвидация', 'Поддерживающая маржа 5 % номинала в упрощённой '
         'сущности Fractal. В случае ликвидации шорта спот закрывается, повторный '
         'вход прекращается. Уровень проверяется ежечасно.'),
    ], [140, W - 140])
    heading('Калибровка')
    para(f'Данные до 22.12.2025 используются для прогрева. На отрезке 22.12.2025–30.06.2026 '
         f'проверено 18 комбинаций: d ∈ {{3, 7, 14}} дней, порог входа ∈ {{0 %, 2 %, 4 %}} '
         f'годового funding, фильтр волатильности выключен или задан 80-м перцентилем '
         f'калибровки. Порог выхода на 4 п.п. ниже входного. Критерий выбора — доходность '
         f'за отрезок минус максимальная просадка, при равенстве предпочтителен меньший оборот. '
         f'Выбраны <b>{s["lookback_days"]} дней, пороги {pct(s["entry_annual_carry"], 0)} / '
         f'{pct(s["exit_annual_carry"], 0)}, σ ≤ {pct(s["vol_limit"])}</b>. '
         f'Калибровочный PnL составил {num(c.net_pnl)} USDT. Тест выполняется без переоценки параметров '
         f'с новым стартовым капиталом на 01.07.2026.')
    heading('С чем сравниваем')
    para('Статический хедж открывает пару один раз с тем же распределением 45/55. '
         'Правило Fractal повторно рассчитано на ETH с целевым плечом 0,82 и диапазоном '
         '0,40–1,60. Оригинальный CSV примера на BTC показывает +2,66 % от 1 млн за '
         '01.01–15.02.2024 [3]. Для прямого сравнения используется пересчёт на том же ETH '
         'и с одинаковыми торговыми издержками. Aave — пассивный депозит USDC. '
         'В отдельном контроле гибрид использует тот же сигнал, но вне пары держит деньги без дохода.')
    para('Все четыре траектории строятся через BaseStrategy.run в fractal-defi 1.4.0. '
         'Независимая сверка сопоставляет изменения NAV с funding, движением базиса, '
         'процентами и фактическими записями комиссий в журнале Fractal.', 'small')

    page('Результаты вне выборки')
    labels = ['Гибрид', 'Статический хедж', 'Fractal, диапазон', 'Aave V3 USDC']
    table(['Стратегия', 'PnL, USDT', 'За тест', 'Годовых', 'Sharpe', 'Макс. просадка'],
          [(label, num(row.net_pnl), pct(row.total_return), pct(row.annual_return),
            num(row.sharpe), pct(row.max_drawdown, 3)) for label, row in zip(labels, [a, st, fr, av])],
          [122, 72, 64, 72, 61, W - 391], padding=4)
    para('144 календарных дня. Годовая доходность геометрическая. Sharpe рассчитан по '
         'дневным доходностям при нулевой контрольной ставке и √365. Просадка измерена '
         'по часовому NAV с учётом стартовых расходов. Высокий Sharpe Aave отражает гладкое '
         'начисление в модели и не учитывает редкие потери протокола или депег.', 'small')
    figure('equity.png', 247, 'Рис. 1. Накопленная доходность и просадка. Adaptive — гибрид, '
           'Static — статическая пара, Fractal bands — управление диапазоном плеча.')
    table(['Компонент, USDT', 'Гибрид', 'Статический', 'Fractal', 'Aave'],
          [(label, *[num(row[key]) for row in [a, st, fr, av]])
           for key, label in [('funding', 'Получено funding'), ('basis_pnl', 'Переоценка базиса'),
                              ('interest', 'Проценты Aave'), ('commissions', 'Комиссии'),
                              ('slippage', 'Проскальзывание'), ('gas', 'Gas'),
                              ('transfer_cost', 'Перевод и конвертация')]],
          [162, 83, 86, 83, W - 414], padding=4)
    para(f'Оборот (номинал обеих ног / начальный капитал) {num(a.turnover)}× у гибрида, '
         f'{num(st.turnover)}× у статического хеджа и {num(fr.turnover)}× у Fractal. '
         f'Гибрид держал пару {pct(a.exposure, 1)} времени, провёл {int(a.trade_legs)} исполнений '
         f'по ногам и {int(a.lending_switches)} переходов между Aave и денежным балансом. '
         f'Ликвидаций и выходов по маржинальному порогу на тесте не было.', 'small')

    page('Устойчивость и выводы')
    figure('robustness.png', 160, 'Рис. 2. Фактический недельный funding и чувствительность к '
           'умножению комиссий и проскальзывания. Издержки переводов и gas зафиксированы.')
    low = scenarios.query("strategy == 'Adaptive' and cost_multiple == 0").iloc[0]
    double = scenarios.query("strategy == 'Adaptive' and cost_multiple == 2").iloc[0]
    low_static = scenarios.query("strategy == 'Static' and cost_multiple == 0").iloc[0]
    lower, upper = s['paired_active_minus_static_ci95_annualized']
    para(f'Даже при нулевых торговых комиссиях и проскальзывании гибрид принёс '
         f'{num(low.net_pnl)} USDT против {num(low_static.net_pnl)} '
         f'у статической пары. При удвоении торговых издержек прибыль гибрида снизилась до '
         f'{num(double.net_pnl)} USDT. Фильтр оборвал часть прибыльных периодов: ставки '
         f'были отрицательными лишь в {s["test_funding_negative"]} из '
         f'{s["test_funding_observations"]} событий. В контроле с денежным остатком '
         f'получено {num(cash.net_pnl)} USDT при той же доле времени в позиции.')
    table(['Режим', 'Дней', 'Гибрид', 'Статический', 'Aave'],
          [(label, int(row.days), pct(row.Adaptive), pct(row.Static), pct(row['Aave V3 USDC']))
           for label, (_, row) in zip(['Волатильность выше порога', 'Обычная волатильность',
                                       'Июль–август', 'Сентябрь–ноябрь'], regimes.iterrows())],
          [184, 46, 88, 96, W - 414])
    para(f'В обоих календарных подотрезках статическая пара опередила гибрид. '
         f'Блочный bootstrap (5 000 парных выборок из 7-дневных блоков) даёт '
         f'описательный 95 %-й интервал от {num(lower * 100)} до {num(upper * 100)} п.п. '
         f'для годовой разницы средних дневных доходностей гибрида и статической пары. '
         f'На этой выборке перераспределение капитала снизило пиковое плечо шорта '
         f'относительно статического хеджа ({num(a.peak_leverage)}× против '
         f'{num(st.peak_leverage)}×), но уступило по PnL и по просадке.')
    para('Ограничения: один актив, одна биржа и один тестовый отрезок. Часовой шаг '
         'не видит внутрисвечных ликвидаций и очереди исполнения. Сбои переводов, '
         'спред USDT/USDC, кредитные и смарт-контрактные риски Aave не входят в расчёт.', 'small')
    heading('Источники и воспроизведение')
    para('[1] Ackerer, Hugonnier &amp; Jermann. <link href="https://doi.org/10.3386/w32936">Perpetual Futures Pricing</link>, 2024. '
         '[2] <link href="https://www.binance.com/en/support/faq/detail/360033525031">Binance — Funding Rates.</link> '
         '[3] <link href="https://github.com/Logarithm-Labs/fractal-defi/tree/v1.4.0/examples/basis">Fractal v1.4.0 — basis example.</link> '
         '[4] <link href="https://aave.com/help/supplying/supply-tokens">Aave — Supply Tokens.</link> '
         '[5] <link href="https://yields.llama.fi/chart/7e0661bf-8cf3-45e6-9424-31916d4c7b84">DeFiLlama — Aave V3 Base USDC.</link> '
         '[6] <link href="https://github.com/binance/binance-public-data">Binance Public Data.</link> '
         '[7] <link href="https://docs.coingecko.com/reference/coins-id-market-chart">CoinGecko Market Chart.</link> '
         '[8] Приложенный Aave EDA — снимок Dune USDC Base. '
         '<link href="https://github.com/Archibald02/project-blockchain-eth-basis"><b>Репозиторий с кодом и данными.</b></link>', 'small')

    doc = SimpleDocTemplate(str(OUTPUT), pagesize=A4, leftMargin=48, rightMargin=48,
                            topMargin=64, bottomMargin=52)
    doc.build(items, onFirstPage=footer, onLaterPages=footer)


if __name__ == '__main__':
    main()
