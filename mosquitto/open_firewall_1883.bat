@echo off
REM Allow port 1883 through Windows Firewall (right-click > Run as administrator)
netsh advfirewall firewall add rule name="Mosquitto MQTT 1883" dir=in action=allow protocol=TCP localport=1883
pause
