"""Portable integration tests for the exact C code linked into the iOS app."""
import ctypes as c
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

class ZipTest(unittest.TestCase):
    def test_streaming_and_chunks(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as d:
            libpath=Path(d)/"zip.so"
            subprocess.run(["cc","-Wall","-Wextra","-Werror","-shared","-fPIC",str(root/"SailingRaceLogger/Zip.c"),"-lz","-o",str(libpath)],check=True)
            lib=c.CDLL(str(libpath))
            lib.srl_zip_open.argtypes=[c.c_char_p];lib.srl_zip_open.restype=c.c_void_p
            lib.srl_zip_begin.argtypes=[c.c_void_p,c.c_char_p]
            lib.srl_zip_write.argtypes=[c.c_void_p,c.c_void_p,c.c_size_t]
            lib.srl_zip_end.argtypes=[c.c_void_p]
            lib.srl_zip_close.argtypes=[c.c_void_p]
            lib.srl_zip_abort.argtypes=[c.c_void_p]
            lib.srl_compress_bound.argtypes=[c.c_size_t];lib.srl_compress_bound.restype=c.c_size_t
            lib.srl_compress.argtypes=[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t];lib.srl_compress.restype=c.c_size_t
            lib.srl_decompress.argtypes=[c.c_void_p,c.c_size_t,c.c_void_p,c.c_size_t]
            path=Path(d)/"test.zip"
            handle=lib.srl_zip_open(os.fsencode(path));self.assertTrue(handle)
            payload=(b'1234567890123456789,"boat,\nname"\n'*10000)+os.urandom(190003)
            self.assertEqual(lib.srl_zip_begin(handle,b"accel.csv"),1)
            for i in range(0,len(payload),4093):
                data=payload[i:i+4093];self.assertEqual(lib.srl_zip_write(handle,data,len(data)),1)
            self.assertEqual(lib.srl_zip_end(handle),1)
            self.assertEqual(lib.srl_zip_begin(handle,b"empty.csv"),1);self.assertEqual(lib.srl_zip_end(handle),1)
            self.assertEqual(lib.srl_zip_close(handle),1)
            with zipfile.ZipFile(path) as a:
                self.assertIsNone(a.testzip());self.assertEqual(a.read("accel.csv"),payload);self.assertEqual(a.read("empty.csv"),b"")
            self.assertFalse(lib.srl_zip_open(os.fsencode(path))) # never overwrite
            packed=c.create_string_buffer(lib.srl_compress_bound(len(payload)))
            size=lib.srl_compress(payload,len(payload),packed,len(packed))
            self.assertGreater(size,0)
            out=c.create_string_buffer(len(payload))
            self.assertEqual(lib.srl_decompress(packed,size,out,len(payload)),1);self.assertEqual(out.raw,payload)
            self.assertEqual(lib.srl_decompress(packed,size-1,out,len(payload)),0)
            self.assertEqual(lib.srl_decompress(packed,size,out,len(payload)-1),0)
if __name__=="__main__":unittest.main()
