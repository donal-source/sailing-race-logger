#ifndef SRL_ZIP_H
#define SRL_ZIP_H
#include <stdint.h>
#include <stddef.h>
// ZIP32, streaming deflate, bounded memory. Caller owns the handle until close/abort.
typedef struct SRLZip SRLZip;
SRLZip *srl_zip_open(const char *path);
int srl_zip_begin(SRLZip *zip, const char *name);
int srl_zip_write(SRLZip *zip, const void *bytes, size_t count);
int srl_zip_end(SRLZip *zip);
int srl_zip_close(SRLZip *zip);
void srl_zip_abort(SRLZip *zip);
// zlib-compressed durable SQLite chunks; return zero on failure.
size_t srl_compress_bound(size_t count);
size_t srl_compress(const void *src, size_t count, void *dst, size_t capacity);
int srl_decompress(const void *src, size_t count, void *dst, size_t expected);
#endif
