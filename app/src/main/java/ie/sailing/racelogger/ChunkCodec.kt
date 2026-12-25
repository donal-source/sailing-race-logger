package ie.sailing.racelogger

import java.io.*
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream

/** Lossless bounded frames. Independent chunks allow durable incremental transactions. */
data class ChunkRow(val time:Long,val line:String)
object ChunkCodec {
    fun encode(rows:List<ChunkRow>):ByteArray {
        require(rows.size in 1..2048)
        val out=ByteArrayOutputStream()
        DataOutputStream(GZIPOutputStream(out)).use { data ->
            for(row in rows) {
                val bytes=row.line.toByteArray(Charsets.UTF_8)
                require(bytes.size<=1_048_576)
                data.writeLong(row.time);data.writeInt(bytes.size);data.write(bytes)
            }
        }
        return out.toByteArray()
    }
    fun decode(payload:ByteArray,count:Int,emit:(ChunkRow)->Unit) {
        require(count in 1..2048)
        DataInputStream(GZIPInputStream(ByteArrayInputStream(payload))).use { data ->
            repeat(count) {
                val time=data.readLong();val length=data.readInt()
                require(length in 0..1_048_576) { "Invalid chunk row length" }
                val bytes=ByteArray(length);data.readFully(bytes)
                emit(ChunkRow(time,String(bytes,Charsets.UTF_8)))
            }
            check(data.read()==-1) { "Unexpected trailing chunk data" }
        }
    }
}
