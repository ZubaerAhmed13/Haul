"""Test server: per-connection throttle, ranges, flaky, no-range, hls, limits"""
import json,os,re,time,threading,sys
from http.server import *
ROOT=sys.argv[1]; lock=threading.Lock(); live={}; count={}; clients=set()
class H(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def log_message(s,*a):pass
    def do_GET(s):
        p=s.path.split('?')[0]; mode,_,name=p[1:].partition('/')
        if mode=='_clients':
            with lock: b=json.dumps(sorted(clients)).encode(); clients.clear()
            s.send_response(200);s.send_header('Content-Length',str(len(b)));s.end_headers();return s.wfile.write(b)
        with lock: clients.add((s.client_address[0],mode))
        if mode=='signin' and 'sessionid=abc' not in (s.headers.get('Cookie') or ''): s.send_error(403);return
        if mode=='origin' and '/fast/player.html' not in (s.headers.get('Referer') or ''): s.send_error(403);return
        f=os.path.join(ROOT,name)
        if mode=='nope':pass
        if mode=='page':
            b=(f'<html><head><title>My test clip</title></head><body><video src="/{name}"></video></body></html>').encode()
            s.send_response(200);s.send_header('Content-Type','text/html');s.send_header('Content-Length',str(len(b)));s.end_headers();return s.wfile.write(b)
        if mode=='empty':
            b=b'<html><title>x</title><p>hello';s.send_response(200);s.send_header('Content-Type','text/html');s.send_header('Content-Length',str(len(b)));s.end_headers();return s.wfile.write(b)
        if not os.path.isfile(f): s.send_error(404);return
        size=os.path.getsize(f); r=re.match(r'bytes=(\d+)-(\d*)',s.headers.get('Range') or '')
        with lock: live[p]=live.get(p,0)+1; count[p]=count.get(p,0)+1; n=count[p]; lv=live[p]
        try:
            if mode=='max4' and lv>4: s.send_error(503);return
            if r and mode!='norange':
                a=int(r[1]); b=int(r[2]) if r[2] else size-1; b=min(b,size-1); s.send_response(206); s.send_header('Content-Range',f'bytes {a}-{b}/{size}')
            else: a,b=0,size-1; s.send_response(200)
            s.send_header('Content-Length',str(b-a+1)); s.send_header('ETag','"%d"'%os.path.getmtime(f))
            ct={'html':'text/html','jpg':'image/jpeg','mpd':'application/dash+xml','mp4':'video/mp4','m3u8':'application/vnd.apple.mpegurl','ts':'video/mp2t'}.get(name.rsplit('.',1)[-1],'application/octet-stream'); s.send_header('Content-Type',ct)
            if mode=='named': s.send_header('Content-Disposition',"attachment; filename*=UTF-8''..%2F..%2F%C3%9Cber%20uns.zip")
            s.end_headers()
            rate={'slow':1.5e6,'max4':3e6,'flaky':8e6}.get(mode,0); left=b-a+1; sent=0; cut=2_000_000+ (n*377)%900_000
            with open(f,'rb') as h:
                h.seek(a)
                while left>0:
                    c=h.read(min(65536,left))
                    if mode=='flaky' and sent>cut: s.close_connection=True; s.connection.close(); return
                    s.wfile.write(c); left-=len(c); sent+=len(c)
                    if rate: time.sleep(len(c)/rate)
        except (BrokenPipeError,ConnectionResetError,ValueError): s.close_connection=True
        finally:
            with lock: live[p]-=1
class Quiet(ThreadingHTTPServer):
    request_queue_size=128
    def handle_error(self,*a): pass
Quiet(('127.0.0.1',8099),H).serve_forever()
