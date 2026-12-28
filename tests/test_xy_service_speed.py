import ast
from types import SimpleNamespace as NS
from pathlib import Path
import unittest
from unittest.mock import Mock

class FeedTests(unittest.TestCase):
    def run_case(self,aux,phase,fail='',slot=0):
        src=Path(__file__).resolve().parents[1]/'maintenance/toolhead_variant/xy/common/xy151.py'
        ns=dict(route_pins=NS(),policy=NS(AUXILIARY=aux,DOCK=367.5,PARK=334,RACK_MIN=334,EXIT=(366,361,334),CENTER_CMD='G1 X165 Y115'),
                paths=NS(CENTER=(165,115)),TOOLS=('T1','T2','T3','T4'),time=Mock(),
                permit=Mock(),guard_ready=Mock(),cancel=Mock(),route=lambda *a,parking=False:((236.5 if aux else 238) if parking else 248.5)-70*slot)
        tree=ast.parse(src.read_bytes())
        exec(compile(ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef)
             and n.name in ('pickup','park','service_move','station')],type_ignores=[]),'xy','exec'),ns)
        factor=1
        saved=None
        moves=[]
        def gc(script):
            nonlocal factor,saved
            for line in script.splitlines():
                if line.startswith('SAVE_GCODE_STATE'):saved=factor
                elif line.startswith('RESTORE_GCODE_STATE'):
                    self.assertIn('MOVE=0',line)
                    factor=saved
                elif line.startswith('M220 S'):factor=float(line.split('S')[1])/100
                elif line.startswith(('G1 ','_TOOL_RETRY_')):
                    moves.append((line,factor))
                    if fail=='motion':raise RuntimeError('motion')
        def state(*a):
            self.assertEqual(factor,1)
            if moves and fail=='sensor':raise ValueError('sensor')
            return {'axis_maximum':[380,255,300]}
        d=Mock(sensor_changed=False)
        d.gc.side_effect=gc
        d.state.side_effect=state
        try:ns[phase](d,ns['TOOLS'][slot])
        except (ValueError,RuntimeError) as exc:
            self.assertEqual(str(exc),fail)
            self.assertEqual(len(moves),1)
        else:
            self.assertFalse(fail)
            self.assertEqual(len(moves),5 if phase=='pickup' else 2)
        self.assertEqual(factor,1)
        self.assertIn('T'+str(slot+1)+' SERVICE=1',moves[0][0])
        self.assertTrue(all(f==.8 for _,f in moves),moves)
        d.s.settimeout.assert_called_with(10)

    def test_standard_and_aux(self):
        for aux in (False,True):
            for slot in range(4):
                for phase in ('pickup','park'):
                    for failure in ('','motion','sensor'):
                        with self.subTest(aux=aux,phase=phase,failure=failure,slot=slot):
                            self.run_case(aux,phase,failure,slot)
