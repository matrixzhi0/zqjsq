import json

import pymysql

from china_bond_calculator.data import DatabaseConfig


codes = ["1905238.IB", "2005022.IB", "2005017.IB", "2005021.IB", "2005198.IB", "199008.IB", "231906.IB", "232972.IB", "198347.IB"]
config = DatabaseConfig.from_env_or_file()
conn = pymysql.connect(
    host=config.host,
    user=config.user,
    password=config.password,
    database=config.database,
    charset=config.charset,
)
cur = conn.cursor(pymysql.cursors.DictCursor)
for code in codes:
    print("CODE", code)
    cur.execute("SELECT * FROM cfets_daily WHERE `交易代码`=%s ORDER BY `交易日期` DESC LIMIT 3", (code,))
    rows = cur.fetchall()
    print("CFETS_DAILY", json.dumps(rows, ensure_ascii=True, default=str, indent=2))
conn.close()
