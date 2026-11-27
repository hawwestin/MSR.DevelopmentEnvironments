import subprocess,time

def read_ups(name, host='127.0.0.1'):
 p=subprocess.run(['upsc',f'{name}@{host}'],capture_output=True,text=True,timeout=8,check=True)
 return dict(line.split(':',1) for line in p.stdout.splitlines() if ':' in line)
def online(d):
 s=d.get('ups.status','').split(); return 'OL' in s and 'OB' not in s
def charge(d):
 try:return float(d['battery.charge'])
 except (KeyError,ValueError):return None
def runtime(d):
 try:return int(float(d['battery.runtime']))
 except (KeyError,ValueError):return None
