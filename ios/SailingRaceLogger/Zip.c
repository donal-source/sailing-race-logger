#include "Zip.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>
#include <zlib.h>

#define MAX_ENTRIES 32
typedef struct { char name[128]; uint32_t offset, crc, compressed, original; } Entry;
struct SRLZip { FILE *file; z_stream stream; Entry entries[MAX_ENTRIES]; unsigned count; int active, failed; };
static int bytes(SRLZip *z, const void *p, size_t n) {
    if (z->failed || fwrite(p, 1, n, z->file) != n) { z->failed = 1; return 0; }
    return 1;
}
static void u16(SRLZip *z, uint16_t v) { unsigned char b[]={v & 255, v >> 8}; bytes(z,b,2); }
static void u32(SRLZip *z, uint32_t v) { u16(z,v & 65535); u16(z,v >> 16); }
static int position(SRLZip *z, uint32_t *p) {
    long v=ftell(z->file); if(v<0 || (uint64_t)v>=UINT32_MAX) { z->failed=1;return 0; } *p=(uint32_t)v; return 1;
}
SRLZip *srl_zip_open(const char *path) {
    SRLZip *z=calloc(1,sizeof *z); if(!z) return NULL;
    z->file=fopen(path,"wbx"); if(!z->file){free(z);return NULL;} return z;
}
int srl_zip_begin(SRLZip *z,const char *name) {
    if(!z || z->failed || z->active || z->count>=MAX_ENTRIES || strlen(name)>=sizeof z->entries[0].name) return 0;
    Entry *e=&z->entries[z->count]; strcpy(e->name,name);
    if(!position(z,&e->offset))return 0;
    memset(&z->stream,0,sizeof z->stream);
    if(deflateInit2(&z->stream, Z_DEFAULT_COMPRESSION,Z_DEFLATED,-MAX_WBITS,8,Z_DEFAULT_STRATEGY)!=Z_OK)return 0;
    z->active=1; e->crc=(uint32_t)crc32(0,NULL,0);
    // Bit 3: data descriptor follows compressed payload. ASCII fixed entry names.
    u32(z,0x04034b50);u16(z,20);u16(z,8);u16(z,8);u16(z,0);u16(z,33);
    u32(z,0);u32(z,0);u32(z,0);u16(z,(uint16_t)strlen(name));u16(z,0);bytes(z,name,strlen(name));
    return !z->failed;
}
int srl_zip_write(SRLZip *z,const void *p,size_t n) {
    if(!z || !z->active || z->failed || n>UINT_MAX)return 0;
    Entry *e=&z->entries[z->count];
    if(n>=UINT32_MAX-e->original){z->failed=1;return 0;}
    e->original+=(uint32_t)n; e->crc=(uint32_t)crc32(e->crc,p,(uInt)n);
    z->stream.next_in=(Bytef *)p;z->stream.avail_in=(uInt)n;
    while(z->stream.avail_in) {
        unsigned char out[65536];z->stream.next_out=out;z->stream.avail_out=sizeof out;
        if(deflate(&z->stream,Z_NO_FLUSH)!=Z_OK){z->failed=1;return 0;}
        size_t used=sizeof out-z->stream.avail_out;
        if(used>=UINT32_MAX-e->compressed || !bytes(z,out,used)){z->failed=1;return 0;}
        e->compressed+=(uint32_t)used;
    } return 1;
}
int srl_zip_end(SRLZip *z) {
    if(!z || !z->active || z->failed)return 0;
    Entry *e=&z->entries[z->count]; int result;
    do{
        unsigned char out[65536];z->stream.next_out=out;z->stream.avail_out=sizeof out;
        result=deflate(&z->stream,Z_FINISH);
        size_t used=sizeof out-z->stream.avail_out;
        if((result!=Z_OK && result!=Z_STREAM_END)||used>=UINT32_MAX-e->compressed || !bytes(z,out,used)){z->failed=1;return 0;}
        e->compressed+=(uint32_t)used;
    }while(result!=Z_STREAM_END);
    deflateEnd(&z->stream);z->active=0;
    u32(z,0x08074b50);u32(z,e->crc);u32(z,e->compressed);u32(z,e->original);z->count++;
    return !z->failed;
}
int srl_zip_close(SRLZip *z) {
    if(!z)return 0;
    if(z->active || z->failed){srl_zip_abort(z);return 0;}
    uint32_t offset=0,end=0;position(z,&offset);
    for(unsigned i=0;i<z->count;i++){
        Entry *e=&z->entries[i];u32(z,0x02014b50);u16(z,20);u16(z,20);u16(z,8);u16(z,8);
        u16(z,0);u16(z,33);u32(z,e->crc);u32(z,e->compressed);u32(z,e->original);
        u16(z,(uint16_t)strlen(e->name));u16(z,0);u16(z,0);u16(z,0);u16(z,0);u32(z,0);u32(z,e->offset);
        bytes(z,e->name,strlen(e->name));
    }
    position(z,&end);u32(z,0x06054b50);u16(z,0);u16(z,0);u16(z,z->count);u16(z,z->count);
    u32(z,end-offset);u32(z,offset);u16(z,0);
    int ok=!z->failed; if(fclose(z->file)!=0)ok=0;free(z);return ok;
}
void srl_zip_abort(SRLZip *z){if(!z)return;if(z->active)deflateEnd(&z->stream);fclose(z->file);free(z);}
size_t srl_compress_bound(size_t n){return compressBound((uLong)n);}
size_t srl_compress(const void *src,size_t n,void *dst,size_t cap){
    uLongf len=(uLongf)cap;return compress2(dst,&len,src,(uLong)n,Z_DEFAULT_COMPRESSION)==Z_OK?(size_t)len:0;
}
int srl_decompress(const void *src,size_t n,void *dst,size_t expected){
    uLongf len=(uLongf)expected;return uncompress(dst,&len,src,(uLong)n)==Z_OK && len==expected;
}
