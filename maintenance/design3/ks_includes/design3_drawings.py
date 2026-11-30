"""Read-only illustrations; measurement callbacks remain in their panels."""
from gi.repository import Gtk
import cairo
from ks_includes.design3_geometry import projection,draw_plate

class BedDiagram(Gtk.DrawingArea):
    def __init__(self,size=(1.,1.)):
        super().__init__(hexpand=True,vexpand=False)
        self.size=size;self.set_size_request(-1,200);self.connect('draw',self.draw)
    def draw(self,widget,cr):
        w,h=self.get_allocated_width(),self.get_allocated_height()
        point=projection(w,h,self.size)
        draw_plate(cr,point)
        cr.set_source_rgba(.9,.85,.64,.2);cr.set_line_width(.6)
        for i in range(1,16):
            cr.move_to(*point(0,i/16));cr.line_to(*point(1,i/16));cr.stroke()
        # Illustration only: inset markers around the centre, not motion coordinates.
        for n,x,y in ((1,.2,.8),(2,.8,.8),(3,.8,.2),(4,.2,.2)):
            px,py=point(x,y);cr.set_source_rgb(.83,.85,.85);cr.arc(px,py,9,0,6.283);cr.fill()
            cr.set_source_rgb(.14,.15,.15);cr.set_font_size(11);cr.move_to(px-3.5,py+4);cr.show_text(str(n))

class GapDiagram(Gtk.DrawingArea):
    def __init__(self):
        super().__init__(hexpand=True)
        self.connect('draw',self.draw)
    def draw(self,widget,cr):
        w,h=self.get_allocated_width(),self.get_allocated_height()
        scale=min(w/360,h/240)
        cr.save();cr.translate((w-360*scale)/2,(h-240*scale)/2);cr.scale(scale,scale)
        def metal(points,stops):
            xs=[p[0] for p in points];g=cairo.LinearGradient(min(xs),0,max(xs),0)
            for stop,color in stops:g.add_color_stop_rgb(stop,*color)
            cr.move_to(*points[0])
            for p in points[1:]:cr.line_to(*p)
            cr.close_path();cr.set_source(g);cr.fill_preserve()
            cr.set_source_rgba(.08,.09,.10,.8);cr.set_line_width(.8);cr.stroke()
        silver=[(0,(.24,.27,.29)),(.2,(.70,.74,.76)),(.48,(.36,.39,.41)),(.65,(.91,.93,.93)),(1,(.42,.46,.48))]
        brass=[(0,(.37,.30,.17)),(.22,(.70,.59,.36)),(.5,(.47,.39,.22)),(.78,(.86,.76,.49)),(1,(.53,.45,.27))]
        # Rectangular polished body and its distinct front/side faces.
        metal([(128,8),(210,8),(210,100),(201,108),(137,108),(128,101)],silver)
        cr.set_source_rgba(.93,.96,.96,.8);cr.rectangle(167,9,2,94);cr.fill()
        cr.set_source_rgba(.25,.28,.29,.8);cr.rectangle(169,9,2,94);cr.fill()
        # Exposed steel thread between the body and the brass hexagon.
        metal([(143,108),(195,108),(195,128),(143,128)],silver)
        for y in (112,117,122):
            cr.set_source_rgb(.20,.23,.24);cr.set_line_width(1.6)
            cr.move_to(143,y);cr.line_to(195,y-1.2);cr.stroke()
            cr.set_source_rgba(.93,.95,.95,.8);cr.move_to(144,y+1.8);cr.line_to(194,y+.6);cr.stroke()
        metal([(135,128),(143,124),(195,124),(204,130),(204,155),(195,161),(143,161),(135,155)],brass)
        for x in (145,193):
            cr.set_source_rgba(.93,.83,.57,.5);cr.set_line_width(1);cr.move_to(x,129);cr.line_to(x,157);cr.stroke()
        metal([(156,161),(183,161),(183,174),(177,187),(173,195),(166,195),(156,174)],brass)
        cr.set_source_rgb(.16,.14,.10);cr.rectangle(167.5,194,4,1.5);cr.fill()
        # Fixed explanatory clearance: never follows motion or Z-offset changes.
        metal([(36,220),(304,220),(312,225),(28,225)],[(0,(.43,.41,.32)),(1,(.56,.53,.41))])
        cr.set_source_rgb(.35,.37,.35);cr.rectangle(28,225,284,4);cr.fill()
        cr.set_source_rgb(.85,.85,.85);cr.set_line_width(1.2)
        cr.move_to(238,195);cr.line_to(238,220);cr.stroke()
        for y in (195,220):cr.move_to(232,y);cr.line_to(244,y);cr.stroke()
        cr.set_font_size(13);cr.move_to(252,212);cr.show_text('Z')
        cr.restore()
