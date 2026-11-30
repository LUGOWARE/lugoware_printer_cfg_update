"""Scale plate illustrations using the configured XY measurement region."""
def dimensions(printer):
    try:
        config=printer.get_config_section('bed_mesh')
        lo=[float(v) for v in config['mesh_min'].split(',')]
        hi=[float(v) for v in config['mesh_max'].split(',')]
        size=(abs(hi[0]-lo[0]),abs(hi[1]-lo[1]))
        if min(size)>0:return size
    except (KeyError,ValueError,TypeError,AttributeError):pass
    return (1.,1.)

def projection(width,height,size):
    xsize,ysize=size
    scale=min(width*.86/max(xsize,1),(height-52)/max(ysize*.55,1))
    front=xsize*scale;depth=ysize*.55*scale
    def point(x,y):
        return width/2+(x-.5)*front*(.72+.28*y),12+depth*y
    return point

def draw_plate(cr,point):
    """Shared thin top plate for level and mesh views, without supports."""
    def polygon(points,color):
        cr.set_source_rgb(*color);cr.move_to(*points[0])
        for p in points[1:]:cr.line_to(*p)
        cr.close_path();cr.fill()
    a,b,c,d=[point(x,y) for x,y in ((0,0),(1,0),(1,1),(0,1))]
    polygon([a,b,c,d],(.55,.53,.42))
    polygon([d,c,(c[0],c[1]+5),(d[0],d[1]+5)],(.36,.38,.35))
    polygon([a,d,(d[0],d[1]+5),(a[0],a[1]+3)],(.30,.32,.29))
