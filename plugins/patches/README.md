# Patched XNAT plugins

| Plugin | Upstream | Our change |
|---|---|---|
| `container-service-3.9.0-uq-fat.jar` | [container-service 3.9.0](https://github.com/NrgXnat/container-service/tree/3.9.0) | Mounts the object store read-only in Docker jobs; allows Docker 5 minutes to create a container; tracks single launches and shows container logs |
| `openid-auth-plugin-1.6.0-xpl.jar` | [openid-auth-plugin 1.6.0](https://github.com/NrgXnat/openid-auth-plugin/tree/1.6.0) | Adds `[email_prefix]` to `usernamePattern` |

Rebuild from source; do not edit the JARs:

```bash
git clone -b 3.9.0 https://github.com/NrgXnat/container-service && cd container-service
git apply <this directory>/container-service-3.9.0.patch
docker run --rm -u "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/w" -w /w gradle:jdk21 ./gradlew --no-daemon fatJar
```

For the login plugin, use tag `1.6.0`, its patch, and the tasks `xnatPluginJar test`. Container Service's `unitTest` task also needs PostgreSQL on `localhost:5432`, with database, user and password all set to `test`.
