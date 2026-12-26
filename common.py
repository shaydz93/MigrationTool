#!/usr/bin/env python3
"""
Common utilities for Universal Migration Tool
Shared functions and constants used across migrate.py, restore.py, and verify_image.py
"""

import os
import sys
import shutil
import json
import logging
import platform
import hashlib
import stat
import uuid
from datetime import datetime
from pathlib import Path
from tkinter import END

# --- OS Detection ---
OS = platform.system()
IS_WINDOWS = OS == "Windows"
IS_MAC = OS == "Darwin"

# --- Path Setup ---
def get_script_dir():
    """Get the script directory with fallback"""
    try:
        return Path(__file__).resolve().parent
    except:
        return Path(os.getcwd())

def setup_directories(script_dir):
    """Setup common directories used by migration tools"""
    data_dir = script_dir / "Data"
    logs_dir = script_dir / "Logs"
    reports_dir = script_dir / "Reports"
    
    logs_dir.mkdir(exist_ok=True)
    reports_dir.mkdir(exist_ok=True)
    (data_dir / "Windows").mkdir(exist_ok=True, parents=True)
    (data_dir / "Mac").mkdir(exist_ok=True, parents=True)
    
    return data_dir, logs_dir, reports_dir

# --- Logging Setup ---
def setup_logging(logs_dir, log_prefix="migration"):
    """Setup logging configuration"""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = logs_dir / f"{log_prefix}_{timestamp}.log"
    
    logging.basicConfig(
        filename=log_path, 
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s'
    )
    
    console = logging.StreamHandler()
    console.setLevel(logging.INFO)
    logging.getLogger().addHandler(console)
    
    return log_path

def create_log_function(text_widget=None, root=None, persist=True):
    """Create a log function that writes to both logging and GUI"""
    def log(msg, level="info"):
        if persist:
            getattr(logging, level)(msg)
        if text_widget:
            text_widget.config(state="normal")
            text_widget.insert(END, msg + "\n")
            text_widget.see(END)
            text_widget.config(state="disabled")
            if root:
                root.update_idletasks()
    return log

# --- File Operations ---
def calculate_sha256(file_path, chunk_size=1 << 20):
    digest = hashlib.sha256()
    with open(file_path, 'rb') as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()
def checked_directory(path):
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or
            getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(f"Links and junctions are not supported: {path}")
    if stat.S_ISDIR(info.st_mode):
        return True
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"Not a regular file: {path}")
    return False
def manifest(root):
    entries = {}
    def visit(path):
        key = path.relative_to(root).as_posix()
        if checked_directory(path):
            entries[key] = None
            for child in path.iterdir():
                visit(child)
        else:
            entries[key] = (path.stat().st_size, calculate_sha256(path))
    visit(root)
    return entries
def validate_copy(src, dest):
    source, target = src.resolve(strict=True), dest.resolve()
    if source.is_relative_to(target) or target.is_relative_to(source):
        raise ValueError(f"Overlapping paths: {src} and {dest}")
    if os.path.lexists(dest):
        checked_directory(dest)
def sync_copy(src: Path, dest: Path, log_func=None):
    validate_copy(src, dest)
    expected = manifest(src)
    token = datetime.now().strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex
    stage = dest.with_name(f"{dest.name}.incoming-{token}")
    previous = dest.with_name(f"{dest.name}.prev-{token}")
    dest.parent.mkdir(exist_ok=True, parents=True)
    moved = False
    try:
        if expected['.'] is None:
            shutil.copytree(src, stage, symlinks=True)
        else:
            shutil.copy2(src, stage, follow_symlinks=False)
        if manifest(stage) != expected or manifest(src) != expected:
            raise OSError(f"Verification failed: {src} -> {dest}")
        if os.path.lexists(dest):
            dest.rename(previous)
            moved = True
        try:
            stage.rename(dest)
        except BaseException:
            if moved:
                try:
                    previous.rename(dest)
                except OSError as error:
                    raise OSError(f"Rollback failed. Original retained at {previous}") from error
            raise
    finally:
        if stage.is_symlink() or stage.is_file():
            stage.unlink()
        elif stage.exists():
            shutil.rmtree(stage)
    if log_func:
        log_func(f"Verified: {src} -> {dest}")
        if moved:
            log_func(f"Original retained for recovery: {previous}")
# --- Config Management ---
def load_config(config_file, default_config=None):
    """Load configuration from JSON file with fallback to defaults"""
    if config_file.exists():
        try:
            with open(config_file) as f:
                return json.load(f)
        except Exception:
            pass
    return default_config or {}

def save_config(config_file, config_data, log_func=None):
    """Save configuration to JSON file"""
    try:
        with open(config_file, 'w') as f:
            json.dump(config_data, f, indent=2)
    except Exception as e:
        if log_func:
            log_func(f"Config save failed: {e}", "error")