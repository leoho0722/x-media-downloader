"""第二版：AWS Lambda（Serverless）後端。

- :mod:`.api`：API Gateway 呼叫的 API Lambda，建立與查詢下載工作。
- :mod:`.worker`：非同步執行下載、打包 zip 並上傳 S3 的 Worker Lambda。

需安裝 ``aws`` extra（boto3）。
"""
