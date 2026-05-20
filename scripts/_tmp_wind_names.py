import json

import pymysql

from china_bond_calculator.data import DatabaseConfig


names = ["19深圳债20", "20河北债07", "20河北债02", "24天津债76", "24天津61", "25天津17", "23深圳债55"]
config = DatabaseConfig.from_env_or_file()
conn = pymysql.connect(
    host=config.host,
    user=config.user,
    password=config.password,
    database=config.database,
    charset=config.charset,
)
cur = conn.cursor(pymysql.cursors.DictCursor)
for name in names:
    print("NAME", name)
    cur.execute(
        "SELECT windcode, bondshortname, bondterm, payinterestnum, intereststartdate, duedate, specialprovisions, funduse, priceinfo "
        "FROM wind_bond_issue_primary WHERE bondshortname=%s LIMIT 5",
        (name,),
    )
    rows = cur.fetchall()
    print(json.dumps(rows, ensure_ascii=True, default=str, indent=2))
conn.close()
