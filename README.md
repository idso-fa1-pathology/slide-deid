# slide-deid: Pathology whole slide imaging (WSI) de-identification
<img src="./docs/app_interface.png" width="396" height="224" alt="Banner">

### Build App
- Follow these steps to build the app
```
$ git clone https://github.com/idso-fa1-pathology/slide-deid
$ cd slide-deid
$ python -m pip install -r requirements.txt
$ python -m PyInstaller --clean --onefile --noconsole --exclude-module tkinter --exclude-module _tkinter --icon="assets\deid_icon.ico" SlideDeID.py
```
- Generated app (SlideDeID) will be saved under **dist** subfolder

### Notes
- **Supported scanners:** Leica Aperio series (svs), and Hamamatsu NanoZoomer series (ndpi).

### Disclaimer
This code repo is intended exclusively for research purposes and is not intended for clinical use.
