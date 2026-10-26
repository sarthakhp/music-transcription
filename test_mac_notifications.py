from unittest import mock

from api.services import mac_notifications


def test_banner_text_is_escaped_for_applescript():
    assert mac_notifications._applescript_string('He said "hi"\\\nnow') == '"He said \\"hi\\"\\\\ now"'


def test_other_systems_show_nothing():
    with mock.patch.object(mac_notifications.platform, "system", return_value="Linux"), \
         mock.patch.object(mac_notifications.subprocess, "run") as run:
        mac_notifications.notify_mac("t", "m")
    run.assert_not_called()


def test_a_failing_banner_never_raises():
    with mock.patch.object(mac_notifications.platform, "system", return_value="Darwin"), \
         mock.patch.object(mac_notifications.subprocess, "run", side_effect=OSError("no osascript")):
        mac_notifications.notify_mac("t", "m")
