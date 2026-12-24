"""Offline synthetic regression. No printer access. Original-file tests stay separate."""
from pathlib import Path
import tempfile, unittest
import test_exclude_tool_guard as tools
import test_first_included_tool as first
import test_exclude_wipe as wipe

def generate(folder, bench):
    path = Path(folder) / ('synthetic-wipe.txt' if bench else 'synthetic-pair.txt')
    names = (['3DBENCHY.DRC_ID_%d_COPY_0' % i for i in range(4)] if bench else
             ['KEEP_A','KEEP_B','OBJ_3_BODY13.STL_ID_2_COPY_0','OBJ_4_BODY6.STL_ID_3_COPY_0'])
    with path.open('w', encoding='ascii', newline='\n') as f:
        print('START_PRINT TEMP=220', file=f)
        start = f.tell()
        for layer in range(150):
            for i in (range(4) if layer%2==0 else reversed(range(4))):
                slot=i if bench else min(i,2)
                print(f'CHANGE_TOOL NEXT_TOOL={slot} TEMP={220+slot*5} MVS=12 PRIME_TYPE=normal TC_DERETRACT_EXTRA={slot}',file=f)
                def part():
                    print(f'EXCLUDE_OBJECT_START NAME={names[i]}\nG1 X10 E0.1\nEXCLUDE_OBJECT_END NAME={names[i]}',file=f)
                part()
                if bench:
                    print('G1 E-.4 F2100\n;WIPE_START\nG1 F6000\nG1 X2 Y3 E-.1\n;WIPE_END',file=f)
                    part()
    return path,names,start

class Synthetic(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=tmp.name

    def test_all(self):
        p,_,_=generate(self.folder,False)
        t=tools.Tests()
        guard,count=t.simulate(p,[])
        self.assertEqual((count,guard.skipped,set(t.calls)),(600,0,{0,1,2}))

    def test_pair(self):
        p,names,_=generate(self.folder,False)
        t=tools.Tests()
        guard,count=t.simulate(p,names[2:])
        self.assertEqual((count,guard.skipped,set(t.calls)),(300,300,{0,1}))

    def test_first(self):
        path,names,pos=generate(self.folder,True)
        t=first.Tests()
        t.setUp()
        self.addCleanup(t.tearDown)
        t.r.sd.file_path=lambda:str(path)
        t.r.sd.get_file_position=lambda:pos
        for i in (1,2,3):
            t.r.exclude.excluded_objects=names[:i]
            name,params=t.r.select_first(t.defaults,t.cmd)
            self.assertEqual((name,params['NEXT_TOOL'],params['TC_DERETRACT_EXTRA']),(names[i],str(i),str(i)))

    def test_wipe(self):
        path,names,_=generate(self.folder,True)
        t=wipe.Tests()
        g=t.guard(path)
        g.exclude.current_object=None
        g.exclude.excluded_objects=[names[i] for i in (0,2,3)]
        current=None
        blocked=kept=0
        with path.open('rb') as f:
            for raw in f:
                t.pos=f.tell()
                line=raw.decode().split(';',1)[0].strip()
                if not line:continue
                op=line.split()[0]
                match=wipe.m.NAME.search(line)
                if op=='EXCLUDE_OBJECT_START':
                    current=g.exclude.current_object=match.group(1).upper()
                elif op=='EXCLUDE_OBJECT_END':
                    current=None
                    g.end_object(wipe.Cmd(match.group(1).upper()))
                elif op=='G1':
                    if current is None and g.exclude.current_object in g.exclude.excluded_objects:blocked+=1
                    if current==names[1]:
                        self.assertEqual(current,g.exclude.current_object)
                        kept+=1
        self.assertEqual((g.filtered_wipe_gaps,blocked,kept),(450,1350,300))

if __name__=='__main__':unittest.main()
