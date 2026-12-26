#include <zlib.h>

// The caller bounds dimensions and allocates one extra byte when inflating.
// Require the end marker and consume the entire member, including on Apple.
static inline unsigned hx_inflate(const unsigned char *src, unsigned size,
                                  unsigned char *dst, unsigned capacity) {
  z_stream stream = {0};
  if (inflateInit2(&stream, -15) != Z_OK) return 0;
  stream.next_in = (Bytef *)src;
  stream.avail_in = size;
  stream.next_out = dst;
  stream.avail_out = capacity;
  int status = inflate(&stream, Z_FINISH);
  inflateEnd(&stream);
  return status == Z_STREAM_END && !stream.avail_in ? (unsigned)stream.total_out : 0;
}

#ifdef __linux__
static inline unsigned hx_deflate(const unsigned char *src, unsigned size,
                                  unsigned char *dst, unsigned capacity) {
  z_stream stream = {0};
  if (deflateInit2(&stream, 5, Z_DEFLATED, -15, 8, Z_DEFAULT_STRATEGY) != Z_OK) return 0;
  stream.next_in = (Bytef *)src;
  stream.avail_in = size;
  stream.next_out = dst;
  stream.avail_out = capacity;
  int status = deflate(&stream, Z_FINISH);
  deflateEnd(&stream);
  return status == Z_STREAM_END ? (unsigned)stream.total_out : 0;
}
#endif
