// Run inside MinIO on readiness, once per server start.
package main

import (
 "context"
 "log"
 "os"
 "time"

 admin "github.com/minio/madmin-go/v3"
 "github.com/minio/minio-go/v7"
 "github.com/minio/minio-go/v7/pkg/credentials"
)

func check(err error) {
 if err != nil { log.Fatal(err) }
}

func main() {
 ctx, cancel := context.WithTimeout(context.Background(), 8*time.Second)
 defer cancel()
 const host = "127.0.0.1:9000"
 root, password := os.Getenv("MINIO_ROOT_USER"), os.Getenv("MINIO_ROOT_PASSWORD")
 a, err := admin.New(host,root,password,false)
 check(err)
 s, err := minio.New(host,&minio.Options{Creds: credentials.NewStaticV4(root,password,"")})
 check(err)
 for _, b := range []string{"formatguard-main","formatguard-quarantine"} {
  exists, err := s.BucketExists(ctx,b)
  check(err)
  if !exists { check(s.MakeBucket(ctx,b,minio.MakeBucketOptions{})) }
 }
 policy := []byte(`{"Version":"2012-10-17","Statement":[
 {"Effect":"Allow","Action":["s3:GetBucketLocation","s3:ListBucket"],"Resource":["arn:aws:s3:::formatguard-main","arn:aws:s3:::formatguard-quarantine"]},
 {"Effect":"Allow","Action":["s3:GetObject","s3:PutObject"],"Resource":["arn:aws:s3:::formatguard-main/*","arn:aws:s3:::formatguard-quarantine/*"]}]}`)
 check(a.AddCannedPolicy(ctx,"fg-router",policy))
 check(a.AddUser(ctx,"fg-router",os.Getenv("MINIO_SECRET_KEY")))
 check(a.SetPolicy(ctx,"fg-router","fg-router",false))
}
