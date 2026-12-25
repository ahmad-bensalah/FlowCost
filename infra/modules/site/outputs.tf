output "bucket" {
  value = aws_s3_bucket.tracks.bucket
}

output "shards" {
  value = aws_kinesis_stream.points.shard_count
}
