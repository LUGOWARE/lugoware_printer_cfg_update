from panels.fine_tune import Panel as FineTune
from gi.repository import Gtk
class Panel(FineTune):
    def __init__(self,screen,title=None):
        super().__init__(screen,title or _('Print speed'))
        layout=self.content.get_children()[0]
        self._retained_tuning_cards=list(layout.get_children())
        for i,card in enumerate(self._retained_tuning_cards):
            if i!=1:layout.remove(card)
        layout.set_valign(Gtk.Align.START)
        selected=self._retained_tuning_cards[1]
        selected.set_size_request(-1,156)
        layout.set_child_packing(selected,False,True,0,Gtk.PackType.START)
