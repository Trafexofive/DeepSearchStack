# `make client` from the folder above: builds bin/dss without a compiler on this machine.
FROM gcc:15 AS build
WORKDIR /src
COPY Makefile ./
COPY src ./src
COPY tests ./tests
RUN make -j4 build/inkcell.ready && make -j4 test all && mv ../bin/dss /dss

FROM scratch
COPY --from=build /dss /dss
