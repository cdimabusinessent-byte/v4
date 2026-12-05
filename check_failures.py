import sqlite3
conn = sqlite3.connect('beacon.db')
cursor = conn.cursor()
cursor.execute('SELECT id, status, error FROM execution_requests WHERE status="FAILED" ORDER BY created_at DESC LIMIT 10')
failed = cursor.fetchall()
print('FAILED EXECUTION REQUESTS:')
for req in failed:
    print(f'ID: {req[0]}, Status: {req[1]}, Error: {req[2]}')
cursor.execute('SELECT id, status, error FROM mt5_execution_jobs WHERE status="FAILED" ORDER BY submitted_at DESC LIMIT 10')
failed_jobs = cursor.fetchall()
print('\nFAILED MT5 EXECUTION JOBS:')
for job in failed_jobs:
    print(f'ID: {job[0]}, Status: {job[1]}, Error: {job[2]}')
conn.close()