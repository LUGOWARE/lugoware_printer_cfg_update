from ks_includes.widgets.bedmap import BedMap
from gi.repository import Pango, PangoCairo
from ks_includes.design3_geometry import projection,draw_plate

class Design3BedMap(BedMap):
    """Draw the native, orientation-correct measured matrix on the FLEX4 plate."""
    def draw_graph(self,da,ctx):
        w,h=da.get_allocated_width(),da.get_allocated_height()
        size=getattr(self,'plate_dimensions',(1.,1.))
        if self.rotation in (90,270):size=size[::-1]
        point=projection(w,h,size)
        def polygon(points,color):
            ctx.set_source_rgb(*color);ctx.move_to(*points[0])
            for p in points[1:]:ctx.line_to(*p)
            ctx.close_path();ctx.fill_preserve();ctx.set_source_rgb(.62,.62,.57);ctx.set_line_width(.7);ctx.stroke()
        draw_plate(ctx,point)
        matrix=self.bm
        counts=getattr(self,'probe_counts',(5,5))
        cols=len(matrix[0]) if matrix else counts[0];rows=len(matrix) if matrix else counts[-1]
        for r in range(rows):
            for c in range(cols):
                value=matrix[r][c] if matrix else None
                tone=max(-.18,min(.18,float(value or 0)))
                polygon([point(c/cols,r/rows),point((c+1)/cols,r/rows),point((c+1)/cols,(r+1)/rows),point(c/cols,(r+1)/rows)],(.48+tone,.46,.36-tone))
                if value is not None:
                    x,y=point((c+.5)/cols,(r+.55)/rows);text=f'{value:.2f}'
                    ctx.set_font_size(10);ctx.set_source_rgb(.95,.95,.95)
                    ext=ctx.text_extents(text);ctx.move_to(x-ext.width/2,y);ctx.show_text(text)
        ctx.set_source_rgb(.72,.72,.72);ctx.set_font_size(12)
        layout=PangoCairo.create_layout(ctx)
        layout.set_font_description(Pango.FontDescription('Sans 10'))
        layout.set_text(f'{rows} × {cols} · mm' if matrix else _('No mesh has been loaded'),-1)
        ctx.move_to(8,h-19);PangoCairo.show_layout(ctx,layout)
