from xy_unit import MODEL, AUXILIARY
import xy_paths as paths
W = MODEL == 'W'
if MODEL not in ('M','L','W') or MODEL != paths.MODEL:
    raise ValueError('Model and calibration geometry do not match')
RECOVERY53 = False
if W:
    import skip_w as routing
else:
    import skip_m as routing

RACK_MIN, DOCK, EXIT, PARK = ((375,367.5,(366,361,334.5),334)
                               if W else (271,263.5,(262,257,230.5),230))
SAFE_X, SAFE_Y = (305,228) if W else (210,210)
REACH = (295,218) if W else (200,205)
RESUME_X = (36,294) if W else (20,200)
CENTER_CMD='G1 X%g Y%g' % paths.CENTER
def verify_layout(cfg):
    if (cfg.get('lugo_diagnostics',{}).get('model','').upper()!=MODEL
            or cfg['stepper_x']['position_max']!=(381 if W else 277)
            or cfg['stepper_y']['position_max']!=257):
        raise ValueError(MODEL+' 시험기 이동 범위 확인 필요')
