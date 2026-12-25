package ie.sailing.racelogger

fun main() {
    val sample=listOf(
        ChunkRow(9223372036854775806L,"segment,1,123,ns,123,124,1700000000000,system_anchor,,1.234"),
        ChunkRow(8,"segment,2,8,ns,8,9,,system_anchor,,\"with comma, newline\nand µT\""),
        ChunkRow(8,""),
        ChunkRow(-50,"last")
    )
    val encoded=ChunkCodec.encode(sample)
    val decoded=mutableListOf<ChunkRow>()
    ChunkCodec.decode(encoded,sample.size){decoded.add(it)}
    check(decoded==sample)
    check(runCatching { ChunkCodec.decode(encoded,1){} }.isFailure)
    check(runCatching { ChunkCodec.decode(encoded,5){} }.isFailure)
    val corrupt=encoded.copyOf();corrupt[corrupt.lastIndex-4]=(corrupt[corrupt.lastIndex-4].toInt() xor 1).toByte()
    check(runCatching { ChunkCodec.decode(corrupt,sample.size){} }.isFailure)
    val full=List(2048){ChunkRow(it.toLong(),"segment,$it,common repeated text")}
    val result=mutableListOf<ChunkRow>()
    ChunkCodec.decode(ChunkCodec.encode(full),full.size){result.add(it)}
    check(full==result)
    println("ChunkCodec round-trip, limits, and corruption checks passed")
}
