from gi.repository import Adw, Gtk

SYSTEM = []


def apply(enabled):
    settings = Gtk.Settings.get_default()
    if not SYSTEM:
        SYSTEM.append(settings.props.gtk_enable_animations)
    settings.props.gtk_enable_animations = enabled and SYSTEM[0]


def play(widget, animation):
    previous = getattr(widget, "running_animation", None)
    if previous:
        previous.pause()
    widget.running_animation = animation
    animation.play()


def fade_in(widget):
    animation = Adw.TimedAnimation(widget=widget, value_from=0, value_to=1, duration=200,
                                   easing=Adw.Easing.EASE_OUT_CUBIC,
                                   target=Adw.CallbackAnimationTarget.new(widget.set_opacity))
    play(widget, animation)


def spring(widget, start, end, setter):
    animation = Adw.SpringAnimation(widget=widget, value_from=start, value_to=end, clamp=True,
                                    spring_params=Adw.SpringParams.new(1, 1, 300),
                                    target=Adw.CallbackAnimationTarget.new(setter))
    animation.set_epsilon(0.001)
    play(widget, animation)
