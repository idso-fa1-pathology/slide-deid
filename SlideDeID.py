# -*- coding: utf-8 -*-

import os
import sys
import shutil
import struct
import time
from datetime import datetime
from pathlib import Path

import pytz
import tifffile
from PyQt5.QtGui import QIcon
from PyQt5.QtWidgets import QApplication, QWidget, QVBoxLayout, QPushButton, QFileDialog, QLabel, QMessageBox


REPLACE_NAME = "UTMDAnderson"
SLIDE_EXTENSIONS = (".svs", ".ndpi")
DEID_DIR_NAME = "DeidentifiedSlides"
TIMEZONE = "America/Chicago"

# SVS subfile types of the label (1) and macro (9) images
SVS_ASSOCIATED_SUBFILETYPES = (1, 9)
# Hamamatsu NDPI private tags
NDPI_SOURCELENS = 65421   # magnification; -1 = macro (includes label), -2 = map
NDPI_REFERENCE = 65427    # slide barcode / reference text
NDPI_PHI_TAGS = (NDPI_REFERENCE,)
NDPI_ASSOCIATED_LENS = (-1, -2)


def check_slide_scanner(slide_path):
    """Return the scanner type of a slide: AT2, GT450, Motic, NDPI or Unknown."""
    with tifffile.TiffFile(slide_path, mode="rb") as tif:
        if tif.is_ndpi:
            return "NDPI"
        if not tif.is_svs:
            return "Unknown"
        description = tif.pages[0].description
        if "AT2" in description:
            return "AT2"
        if "GT450" in description:
            return "GT450"
        if "Barcode" in description:
            return "Motic"
        return "Unknown"


def copy_rename_slide(slide_path):
    """Copy the slide to <dir>/DeidentifiedSlides/<timestamp><ext> and return the new path."""
    file_dir, file_fullname = os.path.split(slide_path)
    file_extension = os.path.splitext(file_fullname)[1]
    deid_dir = os.path.join(file_dir, DEID_DIR_NAME)
    os.makedirs(deid_dir, exist_ok=True)
    timestamp = datetime.now(tz=pytz.timezone(TIMEZONE)).strftime("%Y%m%d_%H%M%S")
    deid_path = os.path.join(deid_dir, timestamp + file_extension)
    if os.path.exists(deid_path):
        raise FileExistsError(f"Output file already exists: {deid_path}")
    shutil.copyfile(slide_path, deid_path)
    return deid_path


def _get_description_field(description, key):
    """Extract the value of '|<key> = <value>|' from an SVS ImageDescription."""
    parts = description.split(f"|{key} = ", 1)
    if len(parts) < 2:
        raise ValueError(f"'{key}' not found in slide description.")
    return parts[1].split("|", 1)[0]


def _replace_in_descriptions(tif, old, new, page_indices):
    """Replace old with new in the ImageDescription of the given pages."""
    if not old:
        return  # an empty string would be replaced between every character
    for i in page_indices:
        page = tif.pages[i]
        page.tags["ImageDescription"].overwrite(page.description.replace(old, new))


def _zero_page_data(tif, page):
    """Overwrite the image data of a page with zeros."""
    fh = tif.filehandle
    for offset, bytecount in zip(page.dataoffsets, page.databytecounts):
        fh.seek(offset)
        fh.write(b"\0" * bytecount)


def _terminate_ifd_chain_after(tif, page):
    """Make page the last IFD by zeroing its next-IFD offset."""
    fh, fmt = tif.filehandle, tif.tiff
    fh.seek(page.offset)
    tagno = struct.unpack(fmt.tagnoformat, fh.read(fmt.tagnosize))[0]
    fh.seek(page.offset + fmt.tagnosize + tagno * fmt.tagsize)
    fh.write(struct.pack(fmt.offsetformat, 0))


def _remove_trailing_pages(tif, is_associated):
    """Wipe and unlink the trailing pages for which is_associated(page) is True."""
    for page in tif.pages[::-1]:
        if not is_associated(page):
            break
        _zero_page_data(tif, page)
        _terminate_ifd_chain_after(tif, tif.pages[page.index - 1])


def _anonymize_aperio(slide_path, field, replace_name):
    """Shared AT2 / GT450 logic: replace a description field, remove label and macro."""
    with tifffile.TiffFile(slide_path, mode="r+b") as svs:
        assert svs.is_svs
        value = _get_description_field(svs.pages[0].description, field)
        _replace_in_descriptions(svs, value, replace_name, page_indices=(0, 1))
        _remove_trailing_pages(svs, lambda p: p.subfiletype in SVS_ASSOCIATED_SUBFILETYPES)


def anonymize_slide_at2(slide_path, replace_name=REPLACE_NAME):
    _anonymize_aperio(slide_path, "Filename", replace_name)


def anonymize_slide_gt450(slide_path, replace_name=REPLACE_NAME):
    _anonymize_aperio(slide_path, "ScanScope ID", replace_name)


def anonymize_slide_motic(slide_path, replace_name=REPLACE_NAME):
    with tifffile.TiffFile(slide_path, mode="r+b") as svs:
        assert svs.is_svs
        barcode = _get_description_field(svs.pages[0].description, "Barcode")
        _replace_in_descriptions(svs, barcode, replace_name, page_indices=(0,))

        # Tiled pages = WSI + pyramid levels + thumbnail; drop everything after the last one
        tiled_pages = [page for page in svs.pages if page.is_tiled]
        if not tiled_pages:
            raise ValueError("No tiled pages found in Motic slide.")
        _terminate_ifd_chain_after(svs, tiled_pages[-1])


def anonymize_slide_ndpi(slide_path):
    with tifffile.TiffFile(slide_path, mode="r+b") as ndpi:
        assert ndpi.is_ndpi
        fh = ndpi.filehandle

        # Blank identifying text tags in place (same length, layout unchanged)
        for page in ndpi.pages:
            for code in NDPI_PHI_TAGS:
                tag = page.tags.get(code)
                if tag is not None and tag.count > 0:
                    fh.seek(tag.valueoffset)
                    fh.write(b"\0" * tag.count)

        # Remove macro and map pages
        def is_associated(page):
            lens = page.tags.get(NDPI_SOURCELENS)
            return lens is not None and lens.value in NDPI_ASSOCIATED_LENS

        _remove_trailing_pages(ndpi, is_associated)


ANONYMIZERS = {
    "AT2": anonymize_slide_at2,
    "GT450": anonymize_slide_gt450,
    "Motic": anonymize_slide_motic,
    "NDPI": anonymize_slide_ndpi,
}


def deid_slide(slide_path, copy=True):
    """De-identify a slide, by default on a timestamp-named copy. Returns the output path."""
    scanner = check_slide_scanner(slide_path)
    anonymize = ANONYMIZERS.get(scanner)
    if anonymize is None:
        raise ValueError("Unknown slide scanner type.")
    if not copy:
        anonymize(slide_path)
        return slide_path

    deid_path = copy_rename_slide(slide_path)
    try:
        anonymize(deid_path)
    except Exception:
        os.remove(deid_path)  # never leave a partially de-identified copy behind
        raise
    return deid_path


class DeIDApp(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Slide DeID")
        self.setGeometry(100, 100, 400, 200)
        self.initUI()

    def initUI(self):
        layout = QVBoxLayout()

        # Instruction label
        self.label = QLabel("Select a slide file (svs/ndpi) or a folder containing slide files")
        layout.addWidget(self.label)

        # Buttons for file and folder selection
        self.file_button = QPushButton("Select a slide file")
        self.file_button.clicked.connect(self.select_file)
        layout.addWidget(self.file_button)

        self.folder_button = QPushButton("Select a folder with slide files")
        self.folder_button.clicked.connect(self.select_folder)
        layout.addWidget(self.folder_button)

        # Button to de-identify the selection
        self.deid_button = QPushButton("Slide DeID")
        self.deid_button.clicked.connect(self.deid_files)
        layout.addWidget(self.deid_button)

        # Selected path display
        self.path_label = QLabel("No file or folder selected.")
        layout.addWidget(self.path_label)

        self.selected_path = None
        self.setLayout(layout)

    def select_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "Select Slide File", "", "Slide Files (*.svs *.ndpi)")
        if file_path:
            self.selected_path = file_path
            self.path_label.setText(f"Selected File: {file_path}")

    def select_folder(self):
        folder_path = QFileDialog.getExistingDirectory(self, "Select Folder Containing Slide Files")
        if folder_path:
            self.selected_path = folder_path
            self.path_label.setText(f"Selected Folder: {folder_path}")

    def deid_files(self):
        if not self.selected_path:
            QMessageBox.warning(self, "Warning", "Please select a file or folder first.")
            return

        if os.path.isfile(self.selected_path):
            self.deid_file(self.selected_path)
        elif os.path.isdir(self.selected_path):
            slide_files = sorted(f for f in os.listdir(self.selected_path) if f.lower().endswith(SLIDE_EXTENSIONS))
            if not slide_files:
                QMessageBox.information(self, "Info", "No svs/ndpi files found in the selected folder.")
                return
            n_success = 0
            for slide_file in slide_files:
                full_path = os.path.join(self.selected_path, slide_file)
                n_success += self.deid_file(full_path, success_message=False)
                time.sleep(1.1)  # output names are second-resolution timestamps; avoid collisions
            n_failed = len(slide_files) - n_success
            if n_failed:
                QMessageBox.warning(self, "Done", f"{n_success} slide(s) de-identified, {n_failed} failed.")
            else:
                QMessageBox.information(self, "Success", f"All {n_success} slide(s) de-identified.")
        else:
            QMessageBox.warning(self, "Error", "Invalid path selected.")

    def deid_file(self, file_path, success_message=True):
        """De-identify one slide; return True on success."""
        filename = os.path.basename(file_path)
        try:
            deid_slide(file_path, copy=True)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to de-id {filename}: {e}")
            return False
        if success_message:
            QMessageBox.information(self, "Success", f"{filename} has been de-identified.")
        return True


if __name__ == "__main__":
    app = QApplication(sys.argv)

    # locate icon path
    icon_path = Path(__file__).resolve().parent / "assets" / "deid_icon.ico"
    app.setWindowIcon(QIcon(str(icon_path)))

    window = DeIDApp()
    window.show()
    sys.exit(app.exec_())
