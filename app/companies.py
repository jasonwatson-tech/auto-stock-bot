"""Plain-English one-liners for every ticker on the watchlist."""

DESCRIPTIONS = {
    # Funds (ETFs): one purchase that holds many companies
    "SPY": "A fund that holds the 500 biggest US companies (the S&P 500). Buying it is like buying a slice of the whole US stock market.",
    "QQQ": "A fund that holds the 100 biggest companies on the Nasdaq exchange, mostly technology firms like Apple, Microsoft and Nvidia.",
    "IWM": "A fund that holds about 2,000 smaller US companies (the Russell 2000).",
    "XLK": "A fund that holds the big US technology companies in the S&P 500.",
    "XLF": "A fund that holds big US banks, insurers and other financial companies.",
    "XLV": "A fund that holds big US healthcare companies: drug makers, insurers and medical-device firms.",
    "XLE": "A fund that holds big US oil and gas companies.",
    "XLI": "A fund that holds big US industrial companies: airplanes, machinery, railroads and more.",
    "XLP": "A fund that holds companies selling everyday essentials, like food, drinks and household products. These tend to hold up better in downturns.",
    "XLY": "A fund that holds companies selling things people want but don't strictly need, like cars, restaurants and online shopping.",
    "XLU": "A fund that holds electricity, gas and water utility companies. Usually steady, slower-moving stocks.",
    # Technology
    "AAPL": "Apple makes the iPhone, Mac and iPad, and runs services like the App Store and Apple Music.",
    "MSFT": "Microsoft makes Windows and Office, and runs Azure, one of the biggest cloud-computing services.",
    "NVDA": "Nvidia designs the computer chips (GPUs) that power most AI systems and many video games.",
    "AMZN": "Amazon runs the giant online store and Amazon Web Services (AWS), a big cloud-computing business.",
    "GOOGL": "Alphabet is Google's parent company: Google Search, YouTube, Android and Google Cloud.",
    "META": "Meta owns Facebook, Instagram and WhatsApp, and earns most of its money from ads.",
    "AVGO": "Broadcom makes chips used in networking, phones and data centers, plus business software.",
    "ORCL": "Oracle sells database software and cloud services to businesses.",
    "CRM": "Salesforce makes software that helps businesses manage customers and sales.",
    "AMD": "AMD designs computer processors and graphics chips for PCs, game consoles and data centers.",
    "ADBE": "Adobe makes creative software like Photoshop, plus Acrobat for PDFs.",
    "NFLX": "Netflix is the biggest paid streaming service for movies and TV shows.",
    # Financials
    "JPM": "JPMorgan Chase is the largest US bank, covering everyday banking, credit cards and investment banking.",
    "BAC": "Bank of America is one of the largest US banks for checking accounts, loans and credit cards.",
    "V": "Visa runs the payment network behind Visa cards, earning a small fee on each purchase.",
    "MA": "Mastercard runs the payment network behind Mastercard cards, earning a small fee on each purchase.",
    "GS": "Goldman Sachs is a major investment bank that advises companies, trades and manages money.",
    # Healthcare
    "UNH": "UnitedHealth is the largest US health insurer and also runs doctors' offices and pharmacy services.",
    "LLY": "Eli Lilly is a drug maker known for diabetes and weight-loss medicines.",
    "JNJ": "Johnson & Johnson makes prescription drugs and medical devices.",
    "ABBV": "AbbVie is a drug maker known for immune-system medicines and Botox.",
    "MRK": "Merck is a drug maker known for cancer treatments and vaccines.",
    "TMO": "Thermo Fisher sells lab equipment and supplies to scientists, hospitals and drug makers.",
    # Everyday goods and shopping
    "PG": "Procter & Gamble makes household brands like Tide, Pampers, Gillette and Crest.",
    "KO": "Coca-Cola makes soft drinks and other beverages sold around the world.",
    "PEP": "PepsiCo makes Pepsi drinks and snacks like Lay's, Doritos and Quaker Oats.",
    "COST": "Costco runs membership warehouse stores selling groceries and goods in bulk.",
    "WMT": "Walmart is the largest US retailer, with supermarkets, stores and online shopping.",
    "HD": "Home Depot is the largest US home-improvement store.",
    "MCD": "McDonald's is the world's biggest fast-food restaurant chain.",
    # Energy and industry
    "XOM": "ExxonMobil is the largest US oil and gas company.",
    "CVX": "Chevron is one of the largest US oil and gas companies.",
    "CAT": "Caterpillar makes construction and mining machines like bulldozers and excavators.",
    "GE": "GE Aerospace makes jet engines for airplanes.",
    "HON": "Honeywell makes aerospace parts, building controls and industrial equipment.",
    "UNP": "Union Pacific runs one of the biggest freight railroads in the western US.",
    "LIN": "Linde supplies industrial gases like oxygen, nitrogen and hydrogen to factories and hospitals.",
}

# Industry of each ticker, so the bot doesn't pile into one kind of company.
# Sector funds count toward their industry; broad funds (SPY, QQQ, IWM) are "Whole market".
SECTORS = {
    "SPY": "Whole market", "QQQ": "Whole market", "IWM": "Whole market",
    "XLK": "Technology", "XLF": "Banks & finance", "XLV": "Healthcare", "XLE": "Energy",
    "XLI": "Industrial", "XLP": "Everyday goods", "XLY": "Shopping & leisure", "XLU": "Utilities",
    "AAPL": "Technology", "MSFT": "Technology", "NVDA": "Technology", "AVGO": "Technology",
    "ORCL": "Technology", "CRM": "Technology", "AMD": "Technology", "ADBE": "Technology",
    "AMZN": "Shopping & leisure", "GOOGL": "Communication", "META": "Communication", "NFLX": "Communication",
    "JPM": "Banks & finance", "BAC": "Banks & finance", "V": "Banks & finance", "MA": "Banks & finance", "GS": "Banks & finance",
    "UNH": "Healthcare", "LLY": "Healthcare", "JNJ": "Healthcare", "ABBV": "Healthcare", "MRK": "Healthcare", "TMO": "Healthcare",
    "PG": "Everyday goods", "KO": "Everyday goods", "PEP": "Everyday goods", "COST": "Everyday goods", "WMT": "Everyday goods",
    "HD": "Shopping & leisure", "MCD": "Shopping & leisure",
    "XOM": "Energy", "CVX": "Energy",
    "CAT": "Industrial", "GE": "Industrial", "HON": "Industrial", "UNP": "Industrial", "LIN": "Industrial",
}


def sector(symbol: str) -> str | None:
    """None for tickers we don't know (stocks you added yourself): those aren't limited."""
    return SECTORS.get(symbol)
