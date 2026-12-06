# 授权与订单服务部署说明

这是独立于客户端的一台授权服务器。客户端只做代理和离线验签，私钥只保存在本服务。

## 1. 本地启动

```powershell
cd E:\数字人视频生成器
python license_server/app.py
```

默认监听 `0.0.0.0:8790`，可用环境变量改端口：

```powershell
$env:DGV_LICENSE_PORT = "8790"
```

客户端本地调试可在「订单管理 → 授权服务连接」填 `http://127.0.0.1:8790`。
正式用户端必须填公网 HTTPS 地址，并在打包前写入 `data/factory.json`。

## 2. 正式部署（必须先有 HTTPS 域名）

推荐结构：

```text
用户客户端  →  https://license.example.com  →  nginx  →  127.0.0.1:8790
```

nginx 示例：

```nginx
server {
    listen 443 ssl;
    server_name license.example.com;

    ssl_certificate     /etc/letsencrypt/live/license.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/license.example.com/privkey.pem;

    location / {
        proxy_pass http://127.0.0.1:8790;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
    }
}
```

启动示例（Linux）：

```bash
pip install -r license_server/requirements.txt
export DGV_ADMIN_TOKEN='换成你自己的强随机令牌'
gunicorn -w 2 -b 127.0.0.1:8790 license_server.app:app
```

Windows 可用 waitress：

```powershell
pip install waitress
waitress-serve --listen=127.0.0.1:8790 license_server.app:app
```

## 3. 必须修改的安全项

1. `DGV_ADMIN_TOKEN` 必须改成强随机值，不能继续用默认 `dev-admin-token`。
2. `license_server/keys/private_seed.hex` 只能放在授权服务器，禁止打包进客户端、禁止上传网盘或发给用户。
3. 客户端只内置公钥 `core/license_token.py` 中的 `PUBLIC_KEY_HEX`。
4. 正式环境必须使用 HTTPS；微信/支付宝及聚合支付服务商通常不接受 HTTP 回调。
5. 定期备份 `license_server/data/license.db` 和 `license_server/keys/private_seed.hex`。

## 4. 套餐价格

编辑 `license_server/data/plans.json`，单位是分：

```json
{
  "currency": "CNY",
  "plans": {
    "1y":   {"personal": 9900,  "team": 29900},
    "3y":   {"personal": 19900, "team": 59900},
    "life": {"personal": 39900, "team": 129900}
  }
}
```

当前默认价：个人版 99 / 199 / 399 元，团队版 299 / 599 / 1299 元。改完不需要重启，下一次读取生效。

## 5. 聚合支付接入

当前 `payment.json` 是手动通道：

```json
{
  "provider": "manual",
  "notify_url": "",
  "create_url": "",
  "query_url": "",
  "app_id": "",
  "mch_id": "",
  "api_key": "",
  "sign_header": "X-DGV-Signature"
}
```

拿到服务商参数后：

- `provider` 改为服务商要求的标识，不能再用 `manual`。
- `create_url`：创建支付并返回二维码/跳转链接的接口。
- `query_url`：主动查单接口，客户端轮询时使用。
- `notify_url`：`https://license.example.com/api/payments/notify/<provider>`。
- `api_key`：回调验签密钥，必须配置；未配置时服务会拒绝回调。
- `sign_header`：服务商签名头名称，默认 `X-DGV-Signature`。

`payments.py` 使用通用字段映射：下单返回 `qr_payload / code_url / qr_code / pay_url`，查单返回 `trade_status / status`、`amount_fen / total_fee`。如果服务商字段不同，只改 `payments.py` 的三个映射函数，不要把服务商私有逻辑写进客户端。

回调必须同时校验签名和金额；金额与订单不一致会拒绝。支付成功后订单变为 `paid`，授权自动签发，客户端轮询拿到新票据后立即续期。

## 6. 授权与续费规则

- 试用 15 天，不限生成时长、不限生成数量。
- 个人版 2 台设备，团队版 15 台设备。
- 1 年版 / 3 年版 / 永久版。
- 续费从原到期日顺延，不吞剩余天数。
- 永久版不再允许续费。
- 订单到期后软锁：视频库可查看；发布、批量混剪创建、新建音色、新建形象、数字人生成暂停。
- 旧版 HMAC 授权码已停用。老客户需要由管理员在授权服务里重新签发新版授权码，不能继续使用旧码。

## 7. 管理入口

客户端左侧「订单管理」仅管理员模式可见，支持搜索、状态/版本/年限筛选、订单详情、手动确认到账。

也可直接访问服务端备用页面：

```text
https://license.example.com/admin
```

页面里需要填 `DGV_ADMIN_TOKEN`。
