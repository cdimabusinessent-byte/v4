import sqlite3
conn = sqlite3.connect('beacon.db')
cursor = conn.cursor()
cursor.execute('SELECT status, COUNT(*) as count FROM mt5_execution_jobs GROUP BY status')
statuses = cursor.fetchall()
print('MT5 EXECUTION JOB STATUSES:')
for status, count in statuses:
    print(f'{status}: {count}')
cursor.execute('SELECT COUNT(*) FROM mt5_execution_jobs WHERE status="QUEUED"')
queued = cursor.fetchone()[0]
print(f'\nQUEUED JOBS: {queued}')
conn.close()