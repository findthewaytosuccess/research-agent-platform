'use strict';
function serverUrl(value) {
  const url = new URL(value);
  const loopback = ['localhost','127.0.0.1','[::1]'].includes(url.hostname);
  if ((url.protocol !== 'https:' && !(loopback && url.protocol === 'http:')) ||
      url.username || url.password || url.search || url.hash || url.pathname !== '/') {
    throw new Error('服务地址必须为 HTTPS 站点根地址；本机开发允许 localhost/127.0.0.1 的 HTTP 地址。');
  }
  return url.origin;
}
module.exports = {serverUrl};
