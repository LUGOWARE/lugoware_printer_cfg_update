from ks_includes.widgets.bedmap import BedMap
from gi.repository import Pango, PangoCairo
from ks_includes.design3_geometry import projection,draw_plate

class Design3BedMap(BedMap):
    """Draw the native, orientation-correct measured matrix on the FLEX4 plate."""
    def draw_graph(self,da,ctx):
        w,h=da.get_allocated_width(),da.get_allocated_height()
        size=getattr(self,'plate_dimensions',(1.,1.))
        if self.rotation in (90,270):size=size[::-1]
        project=projection(w*1.1,h,size)
        def point(x,y):
            u,v=project(x,y)
            if size[0] > size[1]*1.15:
                # A higher viewing angle keeps the rear cells readable on wide beds.
                front=w*.97
                depth=min(h-52,front*.79*size[1]/size[0])
                return w/2+(x-.5)*front*(.82+.18*y),12+depth*y
            return u-w*.05,v
        def polygon(points,color):
            ctx.set_source_rgb(*color);ctx.move_to(*points[0])
            for p in points[1:]:ctx.line_to(*p)
            ctx.close_path();ctx.fill_preserve();ctx.set_source_rgb(.62,.62,.57);ctx.set_line_width(.7);ctx.stroke()
        draw_plate(ctx,point)
        matrix=self.bm if self.bm and all(self.bm) else None
        counts=getattr(self,'probe_counts',(5,5))
        cols=len(matrix[0]) if matrix else counts[0];rows=len(matrix) if matrix else counts[-1]
        ctx.set_font_size(14)
        cell=(point(1,0)[0]-point(0,0)[0])/cols
        depth=(point(0,1)[1]-point(0,0)[1])/rows
        widest=max([ctx.text_extents(f'{v:.2f}').width for row in (matrix or []) for v in row]+[1])
        font=min(14,14*(cell-4)/widest,depth*.75)
        for r in range(rows):
            for c in range(cols):
                value=matrix[r][c] if matrix else None
                tone=max(-.18,min(.18,float(value or 0)))
                polygon([point(c/cols,r/rows),point((c+1)/cols,r/rows),point((c+1)/cols,(r+1)/rows),point(c/cols,(r+1)/rows)],(.48+tone,.46,.36-tone))
                if value is not None:
                    x,y=point((c+.5)/cols,(r+.5)/rows);text=f'{value:.2f}'
                    ctx.set_font_size(font);ctx.set_source_rgb(.95,.95,.95)
                    ext=ctx.text_extents(text);ctx.move_to(x-ext.width/2-ext.x_bearing,y-ext.height/2-ext.y_bearing);ctx.show_text(text)
        ctx.set_source_rgb(.72,.72,.72);ctx.set_font_size(12)
        layout=PangoCairo.create_layout(ctx)
        layout.set_font_description(Pango.FontDescription('Sans 12'))
        layout.set_text(f'{rows} × {cols} · mm' if matrix else _('No mesh has been loaded'),-1)
        ctx.move_to(8,h-25);PangoCairo.show_layout(ctx,layout)
