ARG ZANGO_IMAGE_NAME=kczelthy/zango
ARG ZANGO_IMAGE_TAG=latest

FROM ${ZANGO_IMAGE_NAME}:${ZANGO_IMAGE_TAG}

RUN apt update
RUN pip install gunicorn
RUN apt-get install -y net-tools
RUN apt install ffmpeg -y

ARG HOST_UID
ARG HOST_GID

# Create a non-root user (no sudo in the production image)
RUN groupadd -o -g ${HOST_GID} -r zango_user && \
    adduser --uid $HOST_UID --gid $HOST_GID --disabled-password --gecos "" zango_user

# Set the non-root user as the default user
USER zango_user

COPY init.sh /zango/
COPY start_flower.sh /zango/
WORKDIR /zango/
CMD ["/bin/sh", "init.sh"]
