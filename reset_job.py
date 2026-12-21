import sqlite3
conn = sqlite3.connect('storage/studio.sqlite3')
conn.execute("UPDATE jobs SET status='queued', error_code=NULL, stage='queued' WHERE id='b1b5016dcad147e784539d0652d74b79'")
conn.commit()
conn.close()
print('reset done')
