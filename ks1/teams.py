"""Hand-verified team tables (2026-11-29). key = ESPN abbreviation -> (Kalshi market-ticker code, The Odds API team name).
Kalshi codes were read from every KXNBAGAME / KXNFLGAME market ticker; a team missing here is logged as unmatched, never guessed."""
NBA = {
    "ATL": ("ATL", "Atlanta Hawks"), "BOS": ("BOS", "Boston Celtics"), "BKN": ("BKN", "Brooklyn Nets"),
    "CHA": ("CHA", "Charlotte Hornets"), "CHI": ("CHI", "Chicago Bulls"), "CLE": ("CLE", "Cleveland Cavaliers"),
    "DAL": ("DAL", "Dallas Mavericks"), "DEN": ("DEN", "Denver Nuggets"), "DET": ("DET", "Detroit Pistons"),
    "GS": ("GSW", "Golden State Warriors"), "HOU": ("HOU", "Houston Rockets"), "IND": ("IND", "Indiana Pacers"),
    "LAC": ("LAC", "Los Angeles Clippers"), "LAL": ("LAL", "Los Angeles Lakers"), "MEM": ("MEM", "Memphis Grizzlies"),
    "MIA": ("MIA", "Miami Heat"), "MIL": ("MIL", "Milwaukee Bucks"), "MIN": ("MIN", "Minnesota Timberwolves"),
    "NO": ("NOP", "New Orleans Pelicans"), "NY": ("NYK", "New York Knicks"), "OKC": ("OKC", "Oklahoma City Thunder"),
    "ORL": ("ORL", "Orlando Magic"), "PHI": ("PHI", "Philadelphia 76ers"), "PHX": ("PHX", "Phoenix Suns"),
    "POR": ("POR", "Portland Trail Blazers"), "SAC": ("SAC", "Sacramento Kings"), "SA": ("SAS", "San Antonio Spurs"),
    "TOR": ("TOR", "Toronto Raptors"), "UTAH": ("UTA", "Utah Jazz"), "WSH": ("WAS", "Washington Wizards"),
}
NFL = {
    "ARI": ("ARI", "Arizona Cardinals"), "ATL": ("ATL", "Atlanta Falcons"), "BAL": ("BAL", "Baltimore Ravens"),
    "BUF": ("BUF", "Buffalo Bills"), "CAR": ("CAR", "Carolina Panthers"), "CHI": ("CHI", "Chicago Bears"),
    "CIN": ("CIN", "Cincinnati Bengals"), "CLE": ("CLE", "Cleveland Browns"), "DAL": ("DAL", "Dallas Cowboys"),
    "DEN": ("DEN", "Denver Broncos"), "DET": ("DET", "Detroit Lions"), "GB": ("GB", "Green Bay Packers"),
    "HOU": ("HOU", "Houston Texans"), "IND": ("IND", "Indianapolis Colts"), "JAX": ("JAC", "Jacksonville Jaguars"),
    "KC": ("KC", "Kansas City Chiefs"), "LV": ("LV", "Las Vegas Raiders"), "LAC": ("LAC", "Los Angeles Chargers"),
    "LAR": ("LAR", "Los Angeles Rams"), "MIA": ("MIA", "Miami Dolphins"), "MIN": ("MIN", "Minnesota Vikings"),
    "NE": ("NE", "New England Patriots"), "NO": ("NO", "New Orleans Saints"), "NYG": ("NYG", "New York Giants"),
    "NYJ": ("NYJ", "New York Jets"), "PHI": ("PHI", "Philadelphia Eagles"), "PIT": ("PIT", "Pittsburgh Steelers"),
    "SF": ("SF", "San Francisco 49ers"), "SEA": ("SEA", "Seattle Seahawks"), "TB": ("TB", "Tampa Bay Buccaneers"),
    "TEN": ("TEN", "Tennessee Titans"), "WSH": ("WAS", "Washington Commanders"),
}
SPORTS = {  # sport -> (ESPN path, Kalshi series, Odds API sport key, team table)
    "NBA": ("basketball/nba", "KXNBAGAME", "basketball_nba", NBA),
    "NFL": ("football/nfl", "KXNFLGAME", "americanfootball_nfl", NFL),
}
