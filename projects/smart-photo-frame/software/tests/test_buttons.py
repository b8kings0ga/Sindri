from sindri_photo_frame.buttons import ButtonInterpreter


def test_short_double_long_and_debounce():
    button = ButtonInterpreter()
    button.press(0.0)
    assert button.release(0.01) is None
    assert button.flush(1.0) is None

    button.press(2.0)
    assert button.release(2.1) is None
    assert button.flush(2.4) is None
    assert button.flush(2.6) == "next"

    button.press(3.0)
    assert button.release(3.1) is None
    button.press(3.25)
    assert button.release(3.35) == "rotate"

    button.press(4.0)
    assert button.release(6.6) == "shutdown"
