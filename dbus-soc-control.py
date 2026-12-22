#!/usr/bin/env python

# import normal packages
import platform
import logging
import sys
import os
if sys.version_info.major == 2:
    import gobject
else:
    from gi.repository import GLib as gobject
import time
import math
import requests # for http GET
import configparser # for config/ini file

# our own packages from victron
sys.path.insert(1, os.path.join(os.path.dirname(__file__), '/opt/victronenergy/dbus-systemcalc-py/ext/velib_python'))
from vedbus import VeDbusService
from vedbus import VeDbusItemImport
import dbus

class DBusSoCControlService:
    def __init__(self, servicename, paths, productname='soc-control', connection='SoC-Control service'):
        self._config=None        
        self._valuesUpdated = False
        config = self._getConfig()
        deviceinstance = int(self._getConfigValue('Deviceinstance',1))

        #self._dbusservice = VeDbusService("{}.http_{:02d}".format(servicename, deviceinstance), register=False)
        self._dbusservice = VeDbusService("{}._{:02d}".format(servicename, deviceinstance), register=False)
        self._paths = paths

        logging.debug("%s /DeviceInstance = %d" % (servicename, deviceinstance))

        # Create the management objects, as specified in the ccgx dbus-api document
        self._dbusservice.add_path('/Mgmt/ProcessName', __file__)
        self._dbusservice.add_path('/Mgmt/ProcessVersion', 'Unkown version, and running on Python ' + platform.python_version())
        self._dbusservice.add_path('/Mgmt/Connection', connection)

        # Create the mandatory objects
        self._dbusservice.add_path('/DeviceInstance', deviceinstance)
        self._dbusservice.add_path('/ProductId', 0xFFFF)
        self._dbusservice.add_path('/ProductName', "SoC-Control")
#        self._dbusservice.add_path('/CustomName', displayname["display_name"])
        self._dbusservice.add_path('/FirmwareVersion', "0.1")
#        self._dbusservice.add_path('/Serial',self._serial)
#        self._dbusservice.add_path('/HardwareVersion', self._type)
        self._dbusservice.add_path('/Connected', 1)
        self._dbusservice.add_path('/UpdateIndex', 0)
#        self._dbusservice.add_path('/Position', self.acposition) # 0: ac out, 1: ac in

        # add path values to dbus
        for path, settings in self._paths.items():
            self._dbusservice.add_path(path, settings['initial'], gettextcallback=settings['textformat'], writeable=True, onchangecallback=self._handlechangedvalue)

        self._dbusservice.register()

        # add _update function 'timer'
        gobject.timeout_add(self._getUpdateInterval() * 1000, self._update)

        # add _signOfLife 'timer' to get feedback in log every 5minutes
       # gobject.timeout_add(self._getSignOfLifeInterval()*60*1000, self._signOfLife)

        self._dbusConn = dbus.SessionBus() if 'DBUS_SESSION_BUS_ADDRESS' in os.environ else dbus.SystemBus()

        self._batterySoC = VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/Dc/Battery/Soc')
        self._batterySoCActiveLimit = VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/Control/ActiveSocLimit')
        self._dynESSActive = VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/DynamicEss/Active')
        self._batteryUse = VeDbusItemImport(self._dbusConn,'com.victronenergy.settings', '/Settings/CGwacs/BatteryUse') # 0 = All loads, 1 = onyl critical loads

        self._batterySoCPlus = 25

        value = self._getConfigValue('BatteryPlus')
        if value is not None:
            self._batterySoCPlus=int(float(value))

    def _getConfig(self):
        if self._config!=None:
            print ("get cached config")
            return self._config

        self._config = configparser.ConfigParser()
        workPath = os.path.dirname(os.path.realpath(__file__))
        print ("workPath ", workPath)
        self._config.read(["%s/config.default.ini" % (workPath), "%s/config.ini" % (workPath)])
        self._config.sections()
        print (self._config["DEFAULT"])
        return self._config

    def _getConfigValue(self, param, defaultValue = None):
        config = self._getConfig()
        value = None
        try: # try first an default parameter
            value = config.get('DEFAULT',param)
        except:
            value = None
      
        if value == None and defaultValue != None:
            value = defaultValue

        return value
    

    def _getSignOfLifeInterval(self):
        value = self._getConfigValue('SignOfLifeLog')

        if not value:
            value = 0

        return int(value)

    def _getUpdateInterval(self):
        value = self._getConfigValue('UpdateInterval')

        if not value:
            value = 1

        return int(value)


    def _handlechangedvalue(self, path, value):
        logging.critical("someone else updated %s to %s" % (path, value))

        #if path == '/SetCurrent':
        #elif path == '/AutoStart':
        return True


    def _signOfLife(self):
        self._update_meter_value_id_cache()
        logging.debug("--- Start: sign of life ---")
        logging.debug("Last _update() call: %s" % (self._lastUpdate))
        logging.debug("Last '/Ac/Power': %s" % (self._dbusservice['/Ac/Power']))
        logging.debug("--- End: sign of life ---")
        return True

    def _updateDBUS(self, path, value):
        try:
            if self._dbusservice[path] != value:
              #  print ("updating: ", path, " with: ", value)
                if path == "/UpdateIndex":
                    if self._valuesUpdated==True:
                        self._dbusservice[path] = value
                        self._valuesUpdated=False
                else:
                    self._dbusservice[path] = value
                    self._valuesUpdated=True
        except e:
            print (e)
            return False
    
        return True

    def _update(self):

        #dynESSActive = VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/DynamicEss/Active')

        batterySoC = self._batterySoC.get_value() # VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/Dc/Battery/Soc')
        batterySoCActiveLimit = self._batterySoCActiveLimit.get_value() # VeDbusItemImport(self._dbusConn,'com.victronenergy.system', '/Control/ActiveSocLimit')
        BatteryUse = self._batteryUse.get_value() #VeDbusItemImport(self._dbusConn,'com.victronenergy.settings', '/Settings/CGwacs/BatteryUse') 

        if batterySoCActiveLimit is None:
            batterySoCActiveLimit = 0

        BatterySupportAllLoads = batterySoCActiveLimit +  self._batterySoCPlus
        # BatteryUse: 0 = All loads, 1 = onyl critical loads
        if batterySoC > BatterySupportAllLoads and BatteryUse == 1:
            #logging.info("BatSoC: ". batterySoC. "BatSoC All Loads: ". BatterySupportAllLoads. "BatSoC Active Limit: ". batterySoCActiveLimit. "Battery Use". BatteryUse)
            logging.info(str("BatSoC: {} BatSoC All Loads: {} BatSoC Active Limit: {} Battery Use: {}".format(batterySoC, BatterySupportAllLoads, batterySoCActiveLimit, BatteryUse)) )
            logging.info("switch battery use to 'all system loads'")
            # batterySoC is higher the the treshold for minimum SoC + critical loads lift up and we are on batteryUse mode 1, then we will switch to support both loads
            self._batteryUse.set_value(0)
        elif batterySoC < BatterySupportAllLoads and BatteryUse == 0:
            logging.info(str("BatSoC: {} BatSoC All Loads: {} BatSoC Active Limit: {} Battery Use: {}".format(batterySoC, BatterySupportAllLoads, batterySoCActiveLimit, BatteryUse)) )
            #logging.info("BatSoC: ", batterySoC, "BatSoC All Loads: ", BatterySupportAllLoads, "BatSoC Active Limit: ", batterySoCActiveLimit, "Battery Use", BatteryUse)
            logging.info("switch battery use to 'only critical loads'")
            self._batteryUse.set_value(1)


        # return true, otherwise add_timeout will be removed from GObject - see docs http://library.isr.ist.utl.pt/docs/pygtk2reference/gobject-functions.html#function-gobject--timeout-add
        return True


def main():
    # configure logging
    logging.basicConfig(  format='%(asctime)s,%(msecs)d %(name)s %(levelname)s %(message)s',
                          datefmt='%Y-%m-%d %H:%M:%S',
                          level=logging.INFO,
                          handlers=[
                              #logging.FileHandler("%s/current.log" % (os.path.dirname(os.path.realpath(__file__)))),
                              logging.StreamHandler()
                          ]
                        )

    try:
        logging.info("Start")

        from dbus.mainloop.glib import DBusGMainLoop
        # Have a mainloop, so we can send/receive asynchronous calls to and from dbus
        DBusGMainLoop(set_as_default=True)

        # formatting
        _kwh = lambda p, v: (str(round(v, 2)) + 'kWh')
        _a = lambda p, v: (str(round(v, 1)) + 'A')
        _w = lambda p, v: (str(round(v, 1)) + 'W')
        _v = lambda p, v: (str(round(v, 1)) + 'V')
        _degC = lambda p, v: (str(v) + '°C')
        _s = lambda p, v: (str(v) + 's')
        _n = lambda p, v: (str(v))

        # start our main-service
        pvac_output = DBusSoCControlService(
          servicename='com.victronenergy.control',
          paths={
            '/Session/SoC': {'initial': 0, 'textformat': _n},
            '/Session/TargetSoC': {'initial': 0, 'textformat': _n},
            '/StartAtBatterySoC': {'initial': -1, 'textformat': _n},
          }
        )

        logging.info('Connected to dbus, and switching over to gobject.MainLoop() (= event based)')
        mainloop = gobject.MainLoop()
        mainloop.run()
    except Exception as e:
        logging.critical('Error at %s', 'main', exc_info=e)

if __name__ == "__main__":
    main()

