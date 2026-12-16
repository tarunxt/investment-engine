"""Screener.in India Output 2 CSV column contract."""

EDITION_PREFIX = "screener-in-india-33-input-"
METADATA = ("Name", "NSE Code", "BSE Code", "Data as of")
REQUIRED_TECHNICAL_INPUTS = ("current price", "dma 50", "rsi")
# Screener.in ratio name, imported header, measurement.
INPUTS = (
    ("current price", "Current Price (INR)", "price"),
    ("market capitalization", "Market Capitalization (Rs. Cr.)", "amount"),
    ("high price", "52 Week High (INR)", "price"),
    ("low price", "52 Week Low (INR)", "price"),
    ("return over 1day", "Price Change (%)", "%"),
    ("return over 1week", "Price Change 1 Week (%)", "%"),
    ("return over 1month", "Price Change 1 Month (%)", "%"),
    ("rsi", "RSI (14)", "number"),
    ("macd", "MACD", "number"),
    ("macd previous day", "MACD Previous Day", "number"),
    ("macd signal", "MACD Signal", "number"),
    ("macd signal previous day", "MACD Signal Previous Day", "number"),
    ("volume", "Volume", "shares"),
    ("volume 1week average", "Average Volume 1 Week (shares)", "shares"),
    ("volume 1month average", "Average Volume 1 Month (shares)", "shares"),
    ("dma 50", "DMA 50 (INR)", "price"),
    ("dma 200", "DMA 200 (INR)", "price"),
    ("return on capital employed", "Return on Capital Employed (%)", "%"),
    ("debt to equity", "Debt to Equity", "ratio"),
    ("interest coverage ratio", "Interest Coverage Ratio", "ratio"),
    ("yoy quarterly sales growth", "Quarterly Sales Growth YoY (%)", "%"),
    ("yoy quarterly profit growth", "Quarterly Net Profit Growth YoY (%)", "%"),
    ("net profit latest quarter", "Latest Quarter Net Profit (Rs. Cr.)", "amount"),
    ("net profit preceding quarter", "Preceding Quarter Net Profit (Rs. Cr.)", "amount"),
    ("cash from operations last year", "Last Year Operating Cash Flow (Rs. Cr.)", "amount"),
    ("cash from operations preceding year", "Preceding Year Operating Cash Flow (Rs. Cr.)", "amount"),
    ("profit before tax last year", "Last Year Profit Before Tax (Rs. Cr.)", "amount"),
    ("sales growth 3years", "Sales Growth 3 Years (%)", "%"),
    ("profit growth 3years", "Profit Growth 3 Years (%)", "%"),
    ("price to earning", "P/E", "ratio"),
    ("industry pe", "Industry P/E", "ratio"),
    ("historical pe 3years", "Historical P/E 3 Years", "ratio"),
    ("pledged percentage", "Pledged Percentage (%)", "%"),
)
CSV_HEADERS = (*METADATA, *(header for _, header, _ in INPUTS))

US_METADATA = ("Name", "Symbol", "Exchange", "Data as of")
US_INPUTS = tuple(
    (key, header.replace("(INR)", "(USD)").replace("(Rs. Cr.)", "(USD Million)")
     if measure in {"price", "amount"} else
     "Controlling Holder Pledged Percentage (%)" if key == "pledged percentage" else header, measure)
    for key, header, measure in INPUTS
)
US_CSV_HEADERS = (*US_METADATA, *(header for _, header, _ in US_INPUTS))


def headers_for(market):
    return US_CSV_HEADERS if market == "us" else CSV_HEADERS
